#!/usr/bin/env python3
"""Genera los orquestadores workflow-*.yml de platform-workflows (uno por plataforma y etapa).
Uso: python3 scripts/generate-orchestrators.py && actionlint .github/workflows/workflow-*.yml
Editar aquí (no a mano en los YAML) para mantener las variantes consistentes."""
import os

A = 'main'   # platform-actions
W = 'main'   # platform-workflows
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.github', 'workflows')
E = lambda x: '${{ ' + x + ' }}'   # expresión GitHub
C = lambda k: E(f'needs.validation.outputs.{k}')
MS = '["java","nodejs","golang"]'
# Prefijo de cada orquestador: <prefijo>-<etapa>.yml (etapas: pr, dev, release, prod, rollback)
NAMES = {'aks': 'workflow-backend-ms-aks', 'ocp': 'workflow-backend-ms-ocp', 'fn': 'workflow-backend-fun',
         'android': 'workflow-mobile-android', 'ios': 'workflow-mobile-ios', 'react-native': 'workflow-mobile-react-native'}
MOBILE = '["android","ios","react-native"]'


def wf(name):
    return f'cvch29/platform-workflows/.github/workflows/{name}.yml@{W}'


def act(path):
    return f'cvch29/platform-actions/{path}@{A}'


def inp(name, desc, typ='string', req=True, default=None, choice=None):
    s = f'      {name}:\n        description: "{desc}"\n        type: {typ}\n        required: {"true" if req else "false"}\n'
    if default is not None:
        if typ == 'string':
            d = f"'{default}'" if '"' in default else f'"{default}"'
        else:
            d = default
        s += f'        default: {d}\n'
    return s


def header(name, comment, inputs):
    return f"""name: {name}

{comment.strip()}
#
# Todo pipeline arranca con UN job `validation` (shared-validation): ejecutor, ambiente, runner, versión,
# configuración (vars) y secretos de la plataforma (`secrets: inherit` desde el repo del servicio).
# El servicio solo declara qué es.
on:
  workflow_call:
    inputs:
{inputs}
permissions:
  contents: read

jobs:
"""


def validation_job(stage, family, stack=True, strategy=True, extra=''):
    """Job ÚNICO de validación: contexto + configuración + ejecutor + environments + versión (+ readiness en prod)."""
    # stack: True = input del orquestador · str = fijo (orquestadores por plataforma) · False = sin stack
    s = f"\n      stack: {E('inputs.stack')}" if stack is True else (f"\n      stack: {stack}" if stack else '')
    b = f"\n      branching-strategy: {E('inputs.branching-strategy')}" if strategy else ''
    return f"""  validation:
    name: Validate
    permissions:
      contents: read
      actions: read
      pull-requests: read
    uses: {wf('shared-validation')}
    with:
      stage: {stage}
      family: {family}{s}{b}
      service-name: {E('inputs.service-name')}
{extra}    secrets: inherit # zizmor: ignore[secrets-inherit] config central en shared-validation (decisión de plataforma)
"""


def secrets_block(items):
    return '    secrets:\n' + ''.join(f'      {k}: {E("secrets." + v)}\n' for k, v in items)


AZ_NONPROD = lambda client: [('AZURE_CLIENT_ID', client), ('AZURE_TENANT_ID', 'AZURE_TENANT_ID'),
                             ('AZURE_SUBSCRIPTION_ID', 'AZURE_SUBSCRIPTION_ID_NONPROD')]
PLAT = [('PLATFORM_APP_PRIVATE_KEY', 'PLATFORM_APP_PRIVATE_KEY')]
PORT = [('PORT_CLIENT_ID', 'PORT_CLIENT_ID'), ('PORT_CLIENT_SECRET', 'PORT_CLIENT_SECRET')]
NEXUS = [('NEXUS_USERNAME', 'NEXUS_USERNAME'), ('NEXUS_PASSWORD', 'NEXUS_PASSWORD')]
SONAR = [('SONAR_TOKEN', 'SONAR_TOKEN')]
APP_CHANGED = "needs.validation.outputs.app == 'true'"
# El App ID no es secreto, pero GitHub descarta un output de job si su valor coincide con algún secret disponible
# (validation recibe secrets: inherit). Si se descarta, se toma la variable de org directamente.
# Client ID de la GitHub App de plataforma (variable PLATFORM_APP_CLIENT_ID, validada en shared-validation)
CLIENT_ID = E("needs.validation.outputs.platform-client-id")

# TBD: cherry-pick automático del fix recién fusionado en main a las ramas release/* (label cherry-pick*).
# Job aparte y en paralelo: no bloquea build/deploy de dev; con conflictos abre un PR en borrador para resolverlos.
CHERRY_PICK_JOB = f"""
  cherry-pick:
    name: Cherry-pick
    needs: validation
    if: github.event_name == 'push' && inputs.branching-strategy == 'tbd'
    permissions:
      contents: read
    uses: {wf('shared-cherry-pick')}
    with:
      commit-sha: {E('github.sha')}
      only-labeled: true
      platform-client-id: {CLIENT_ID}
    secrets:
      PLATFORM_APP_PRIVATE_KEY: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
"""



def security_code_job(needs='[validation]'):
    return f"""
  security-code:
    name: Code security
    needs: {needs}
    permissions:
      contents: read
      security-events: write
      actions: read
      pull-requests: write
    uses: {wf('security-code')}
    with:
      stack: {E('inputs.stack')}
      macos-runner: {C('macos-runner')}
"""


def security_job(wfname, with_lines='', contents='read'):
    """PR: SAST CodeQL + SCA (+ mobsfscan en mobile) con el reusable de la plataforma (security-<plataforma>).
    contents='write' cuando el reusable envía el árbol de dependencias al Dependency Graph (Gradle / Android)."""
    w = f"    with:\n{with_lines}" if with_lines else ''
    c = 'write # dependency-submission (árbol de dependencias de Gradle)' if contents == 'write' else 'read'
    return f"""
  security:
    name: Security
    needs: validation
    if: {APP_CHANGED}
    permissions:
      contents: {c}
      security-events: write
      actions: read
      pull-requests: write
    uses: {wf(wfname)}
{w}"""


# ============================================================ MS helpers
REGISTRY_EXPR = E("inputs.stack == 'java' && needs.validation.outputs.nexus-maven-url || (inputs.stack == 'nodejs' && needs.validation.outputs.nexus-npm-url || needs.validation.outputs.nexus-goproxy-url)")


def ms_build_job(version_expr, needs='[validation]', environments='dev', cond=None, target='aks'):
    """Job ÚNICO de empaquetado (dev / release): runtime → IaC (Helm por ambiente + Kyverno + Hadolint) → imagen
    publicada en ACR con SBOM + firma, registrada en Port. Pruebas y Sonar corren en el PR (quality-backend-ms)."""
    c = f'\n    if: {cond}' if cond else ''
    return f"""
  build:
    name: Build
    needs: {needs}{c}
    permissions:
      contents: read
      security-events: write
      id-token: write
    uses: {wf(f'backend-ms-{target}-build')}
    with:
      stack: {E('inputs.stack')}
      service-name: {C('service-name')}
      version: {version_expr}
      publish: true
      environments: {environments}
      runner: {C('runner')}
      registry-url: {REGISTRY_EXPR}
      platform-client-id: {CLIENT_ID}
      platform-charts-ref: {C('platform-charts-ref')}
      registry: {C('registry')}
      port-enabled: {E("needs.validation.outputs.port-enabled == 'true'")}
{secrets_block(NEXUS + PLAT + AZ_NONPROD('AZURE_CLIENT_ID_CI') + PORT)}"""


def ms_quality_job(cond=None):
    """PR / nocturno / manual: build + pruebas + cobertura + Sonar e IaC (values dev/qa/prod), sin publicar nada."""
    c = f'\n    if: {cond}' if cond else ''
    return f"""
  quality:
    name: Quality
    needs: validation{c}
    permissions:
      contents: read
      pull-requests: read
    uses: {wf('quality-backend-ms')}
    with:
      stack: {E('inputs.stack')}
      service-name: {C('service-name')}
      version: {C('label')}
      environments: dev qa prod
      runner: {C('runner')}
      sonar-host-url: {C('sonar-host-url')}
      sonar-project-key: {C('sonar-project-key')}
      registry-url: {REGISTRY_EXPR}
      platform-client-id: {CLIENT_ID}
      platform-charts-ref: {C('platform-charts-ref')}
{secrets_block(SONAR + NEXUS + PLAT)}"""


def ms_deploy_job(jid, name, env, needs, tag_expr, client, cond=None, release_tag=False):
    c = f'\n    if: {cond}' if cond else ''
    rel = RELEASE_TAG_WITH if release_tag else ''
    sec = (AZ_NONPROD(client) if client else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]) + PLAT + PORT
    return f"""
  {jid}:
    name: {name}
    needs: {needs}{c}
    permissions:
      contents: read
      id-token: write
    uses: {wf('backend-ms-aks-deploy')}
    with:
      environment: {env}
      service-name: {C('service-name')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      image-tag: {tag_expr}
      test-suite: {E('inputs.test-suite')}
      aks-resource-group: {C('aks-resource-group-' + env)}
      aks-cluster-name: {C('aks-cluster-name-' + env)}
      platform-client-id: {CLIENT_ID}
      testing-ref: {C('testing-ref')}{rel}
      port-enabled: {E("needs.validation.outputs.port-enabled == 'true'")}
{secrets_block(sec)}"""


# TEMPORAL: publicación en APIM desactivada mientras se valida el E2E. Los jobs api-dev / api-qa / api-prod se
# generan COMENTADOS y publish deja de esperar a api-prod. Para reactivar: APIM_ENABLED = True y regenerar.
APIM_ENABLED = False


def commented(job, reason):
    """Devuelve el job YAML comentado línea a línea (para reactivarlo basta con regenerar con el flag en True)."""
    lines = [ln for ln in job.split("\n")]
    body = "\n".join(("  # " + ln[2:]) if ln.strip() else ln for ln in lines)
    return f"\n  # {reason}{body}"


def api_publish_job(jid, env, needs, url_expr, tag_expr, client):
    job = _api_publish_job(jid, env, needs, url_expr, tag_expr, client)
    return job if APIM_ENABLED else commented(job, "TEMPORAL · APIM desactivado (APIM_ENABLED = False en el generador)")


def _api_publish_job(jid, env, needs, url_expr, tag_expr, client):
    sec = (AZ_NONPROD(client) if client else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')])
    return f"""
  {jid}:
    name: APIM {env}
    needs: {needs}
    if: inputs.openapi-path != ''
    permissions:
      contents: read
      id-token: write
    uses: {wf('backend-api-publish')}
    with:
      environment: {env}
      spec-path: {E('inputs.openapi-path')}
      api-id: {C('service-name')}
      api-path: {E('inputs.api-path')}
      service-url: {url_expr}
      version-label: {tag_expr}
      apim-resource-group: {C('apim-resource-group')}
      apim-name-prefix: {C('apim-name-prefix')}
{secrets_block(sec)}"""


def regression_job(jid, name, env, needs, client, mode='port-forward', base_url='', function_app=False):
    """port-forward: backend-ms en AKS (testing-backend-ms-regression) · url: Function App (testing-backend-fun-regression)."""
    if mode == 'url':
        fn = (f"\n      function-app: func-{C('service-name')}-{env}\n      function-resource-group: {C('func-resource-group-' + env)}"
              if function_app else '')
        uses, target = wf('testing-backend-fun-regression'), f"\n      base-url: {base_url}{fn}"
        sec = (AZ_NONPROD(client) if function_app else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]) + PLAT
    else:
        uses = wf('testing-backend-ms-regression')
        target = f"""
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      aks-resource-group: {C('aks-resource-group-' + env)}
      aks-cluster-name: {C('aks-cluster-name-' + env)}"""
        sec = AZ_NONPROD(client) + PLAT
    return f"""
  {jid}:
    name: {name}
    needs: {needs}
    permissions:
      contents: read
      id-token: write
    uses: {uses}
    with:
      environment: {env}
      service-name: {C('service-name')}
      test-suite: {E('inputs.test-suite')}{target}
      platform-client-id: {CLIENT_ID}
      testing-ref: {C('testing-ref')}
{secrets_block(sec)}"""


def perf_job(needs, target_url=''):
    # Function App (target_url) -> testing-backend-fun-performance · Service en AKS -> testing-backend-ms-performance
    t = (f'\n      target-url: {target_url}' if target_url
         else f"\n      namespace: {E('inputs.namespace')}\n      service-port: {E('inputs.service-port')}")
    return f"""
  performance-qa:
    name: Performance qa
    needs: {needs}
    if: needs.validation.outputs.hotfix != 'true' || inputs.run-performance-on-hotfix
    permissions:
      contents: read
      id-token: write
    uses: {wf('testing-backend-fun-performance' if target_url else 'testing-backend-ms-performance')}
    with:
      service-name: {C('service-name')}{t}
      script: {E('inputs.k6-script')}
      profile: {E('inputs.k6-profile')}
      aks-resource-group: {C('aks-resource-group-qa')}
      aks-cluster-name: {C('aks-cluster-name-qa')}
      platform-client-id: {CLIENT_ID}
      testing-ref: {C('testing-ref')}
{secrets_block(AZ_NONPROD('AZURE_CLIENT_ID_QA') + PLAT)}"""


def dast_job(needs, url):
    return f"""
  dast-qa:
    name: DAST qa
    needs: {needs}
    permissions:
      contents: read
    uses: {wf('security-dast')}
    with:
      target-url: {url}
      scan-type: api
"""


def gates_job(needs, results, tag='needs.validation.outputs.tag', anchor='deploy-qa'):
    env_lines = ''.join(f'          {k.upper().replace("-", "_")}: {E(f"needs.{k}.result")}\n' for k in results)
    keys = ' '.join(f'"{k}=${k.upper().replace("-", "_")}"' for k in results)
    props = ', '.join(f'"{k.replace("-qa", "")}": "{E(f"needs.{k}.result")}"' for k in results)
    return f"""
  gates:
    name: QA gates
    if: always() && needs.{anchor}.result == 'success'
    needs: {needs}
    runs-on: {C('runner')}
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      passed: {E('steps.eval.outputs.passed')}
    steps:
      # skipped solo se permite en pruebas opcionales de hotfix
      - name: Evaluate gates
        id: eval
        env:
{env_lines}        run: |
          set -euo pipefail
          PASSED=true
          GATES=({keys})
          for kv in "${{GATES[@]}}"; do
            k="${{kv%%=*}}"; v="${{kv#*=}}"
            echo "| $k | $v |" >> "$GITHUB_STEP_SUMMARY"
            [[ "$v" == "success" || ( "$v" == "skipped" && "$k" =~ ^(performance-qa|chaos-qa)$ ) ]] || PASSED=false
          done
          echo "passed=$PASSED" >> "$GITHUB_OUTPUT"
          [[ "$PASSED" == "true" ]] || {{ echo "::error::Gates de qa no aprobados: el rc no puede liberarse"; exit 1; }}
      # TEMPORAL: Port deshabilitado
      # - name: Port · gates
      #   if: always() && needs.validation.outputs.port-enabled == 'true'
      #   uses: {act('platform-engineering/port-report')}
      #   with:
      #     client-id: {E('secrets.PORT_CLIENT_ID')}
      #     client-secret: {E('secrets.PORT_CLIENT_SECRET')}
      #     blueprint: release
      #     identifier: {C('service-name')}-{E(tag)}
      #     title: {C('service-name')} {E(tag)}
      #     properties: '{{{props}}}'
      #     relations: '{{"service": "{C('service-name')}"}}'
"""


def tag_rc_job(needs, assets_artifact='', kind='image'):
    a = f"\n      assets-artifact: {assets_artifact}" if kind == 'assets' else ''
    return f"""
  tag-rc:
    name: Tag RC
    needs: {needs}
    permissions:
      contents: read
      actions: read # assets del run (el tag y el Release los crea la App de plataforma)
    uses: {wf('platform-release-rc')}
    with:
      tag: {E('needs.validation.outputs.tag')}{a}
      platform-client-id: {CLIENT_ID}
{secrets_block(PLAT)}"""


def prod_nested_job(family, extra_with):
    return f"""
  prod:
    name: Production
    needs: [validation, gates]
    if: inputs.promote-to-prod && needs.gates.outputs.passed == 'true'
    permissions:
      contents: write
      pull-requests: write
      actions: read
      id-token: write
    uses: {wf(family + '-prod')}
    with:
      rc-tag: {E('needs.validation.outputs.tag')}
      service-name: {E('inputs.service-name')}
{extra_with}      # gates verificados en este mismo run; TBD no integra release/* a main
      gates-workflow: ""
      require-merged-to: ""
    secrets: inherit # zizmor: ignore[secrets-inherit] config central en shared-validation (decisión de plataforma)
"""


COMMON_SVC_IN = (inp('branching-strategy', 'Estrategia de ramas del repositorio (tbd | gitflow).')
                 + inp('service-name', 'Nombre del servicio (vacío = nombre del repositorio).', req=False, default=''))
MS_IN = (inp('stack', 'Stack del microservicio (java | nodejs | golang).') + COMMON_SVC_IN
         + inp('namespace', 'Namespace del servicio en AKS.')
         + inp('service-port', 'Puerto del Service (1-65535).', 'number', False, '8080')
         + inp('test-suite', 'Carpeta de features Karate (vacío = service-name).', req=False, default='')
         + inp('openapi-path', 'Contrato OpenAPI a publicar en APIM (vacío = no se publica).', req=False, default='')
         + inp('api-path', 'Sufijo público en APIM (ej. orders).', req=False, default=''))

# ============================================================ PR (uno por familia)
# Un orquestador por familia (como dev/release/prod/rollback): cada servicio ve solo los jobs de su tecnología,
# sin jobs "skipped" de otras familias. El check requerido sigue siendo "PR / PR gate".
PR_COMMON_IN = (inp('branching-strategy', 'Estrategia de ramas (tbd | gitflow).')
                + inp('service-name', 'Nombre del servicio (vacío = nombre del repositorio).', req=False, default='')
                + inp('ticket-pattern', 'Regex del ticket exigido en título o rama (vacío = no exigir).', req=False, default='[A-Z][A-Z0-9]+-[0-9]+')
                + inp('max-changed-lines', 'Máximo de líneas cambiadas por PR.', 'number', False, '800')
                + inp('require-signed-commits', 'Exigir commits firmados.', 'boolean', False, 'true'))
OPENAPI_IN = inp('openapi-path', 'Contrato OpenAPI (vacío = sin gobierno de API).', req=False, default='')
PR_LINT_JOB = f"""
  pr-lint:
    name: PR lint
    needs: validation
    if: github.event_name == 'pull_request'
    permissions:
      contents: read
      pull-requests: write
    uses: {wf('quality-pr-lint')}
    with:
      branching-strategy: {E('inputs.branching-strategy')}
      runner: {C('runner')}
      ticket-pattern: {E('inputs.ticket-pattern')}
      max-changed-lines: {E('inputs.max-changed-lines')}
      require-signed-commits: {E('inputs.require-signed-commits')}
"""
API_CONTRACT_JOB = f"""
  api-contract:
    name: API contract
    needs: validation
    if: {APP_CHANGED} && inputs.openapi-path != ''
    permissions:
      contents: read
    uses: {wf('backend-api-contract')}
    with:
      spec-path: {E('inputs.openapi-path')}
"""
# TEMPORAL: API contract deshabilitado. Para reactivarlo: quitar este bloque y volver a 'api-contract' en los needs del gate
API_CONTRACT_JOB = "\n  # TEMPORAL: API contract deshabilitado (openapi-path se acepta pero no se usa)\n" + "\n".join(
    ("  # " + l[2:]) if l.strip() else l for l in API_CONTRACT_JOB.strip("\n").split("\n")) + "\n"


def pr_security_job(ios_scheme=False):
    extra = f"\n      ios-scheme: {E('inputs.ios-scheme')}" if ios_scheme else ''
    job = security_code_job('validation').replace("    needs: validation\n", f"    needs: validation\n    if: {APP_CHANGED}\n")
    return job.rstrip('\n') + extra + '\n'


def pr_gate_job(needs):
    return f"""
  gate:
    name: PR gate
    if: always()
    needs: [{', '.join(needs)}]
    runs-on: {E("needs.validation.outputs.runner || 'ubuntu-24.04'")}
    timeout-minutes: 2
    steps:
      - name: Check results
        env:
          NEEDS: {E('toJSON(needs)')}
        run: |
          set -euo pipefail
          echo "$NEEDS" | jq -r 'to_entries[] | "| \\(.key) | \\(.value.result) |"' >> "$GITHUB_STEP_SUMMARY"
          echo "$NEEDS" | jq -e '.validation.result == "success"' >/dev/null \\
            || {{ echo "::error::La validación del pipeline falló"; exit 1; }}
          echo "$NEEDS" | jq -e '[.[].result] | all(. == "success" or . == "skipped")' >/dev/null \\
            || {{ echo "::error::Uno o más checks del PR fallaron o fueron cancelados"; exit 1; }}
"""


PR_HEAD = (
    "#   pull_request ....... sobre el PR · schedule: nocturno sobre la rama por defecto (baseline Sonar/CodeQL,\n"
    "#                        CVEs nuevos, historial completo de secretos) · workflow_dispatch: manual, cualquier rama\n"
    "#   validation ......... ejecutor, etiqueta pr-N | nightly-N | manual-N, cambios, gitleaks, linters de .github/\n"
    "#   pr-lint ............ solo pull_request: título, rama origen -> destino, plantilla, tamaño, commits\n")
PR_TAIL = (
    "#   solo docs .......... validation + pr-lint\n"
    "# ÚNICO lugar donde corren pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks (dev/release solo empaquetan).\n"
    "# \"PR gate\" consolida el resultado: único check requerido en branch protection.")

# ---- backend-ms
ms_pr = header(f"{NAMES['aks']}-pr",
               "# ORQUESTADOR · Verificación de código de backend-ms (java | nodejs | golang) · AKS.\n" + PR_HEAD
               + "#   quality ............ build + pruebas + cobertura + Sonar · IaC (values dev/qa/prod) (quality-backend-ms)\n"
               + "#   security ........... CodeQL + SCA (security-backend-ms) · api-contract: TEMPORAL deshabilitado\n" + PR_TAIL,
               inp('stack', 'Stack del microservicio (java | nodejs | golang).') + PR_COMMON_IN + OPENAPI_IN) \
    + validation_job('pr', 'ms') + PR_LINT_JOB \
    + ms_quality_job(cond=APP_CHANGED) \
    + security_job('security-backend-ms', f"      stack: {E('inputs.stack')}\n") + API_CONTRACT_JOB \
    + pr_gate_job(['validation', 'pr-lint', 'quality', 'security'])
open(f"{OUT}/{NAMES['aks']}-pr.yml", 'w').write(ms_pr)
# backend-ms en OCP: la verificación del PR es idéntica (no despliega); cambia solo el nombre
open(f"{OUT}/{NAMES['ocp']}-pr.yml", 'w').write(ms_pr.replace(f"name: {NAMES['aks']}-pr", f"name: {NAMES['ocp']}-pr", 1)
                                                .replace("golang) · AKS.", "golang) · OpenShift (OCP).", 1))

# ---- backend-fun
FN_PR_BUILD = f"""
  quality:
    name: Quality
    needs: validation
    if: {APP_CHANGED}
    permissions:
      contents: read
      pull-requests: read
    uses: {wf('quality-backend-fun')}
    with:
      runner: {C('runner')}
      sonar-host-url: {C('sonar-host-url')}
      sonar-project-key: {C('sonar-project-key')}
      pip-index-url: {C('nexus-pypi-url')}
{secrets_block(SONAR)}"""
fn_pr = header(f"{NAMES['fn']}-pr",
               "# ORQUESTADOR · Verificación de código de backend-fun (python).\n" + PR_HEAD
               + "#   quality ............ lint + pruebas + pip-audit + Sonar (quality-backend-fun)\n"
               + "#   security ........... CodeQL + SCA (security-backend-fun) · api-contract: TEMPORAL deshabilitado\n" + PR_TAIL,
               inp('stack', 'Stack de la Function (python).') + PR_COMMON_IN + OPENAPI_IN) \
    + validation_job('pr', 'fn') + PR_LINT_JOB + FN_PR_BUILD \
    + security_job('security-backend-fun') + API_CONTRACT_JOB \
    + pr_gate_job(['validation', 'pr-lint', 'quality', 'security'])
open(f"{OUT}/{NAMES['fn']}-pr.yml", 'w').write(fn_pr)


# ============================================================ MS DEV
ms_dev = header(f"{NAMES['aks']}-dev", """# ORQUESTADOR · backend-ms (Java | Node.js | Go en AKS) · integración + DESARROLLO.
#   TBD: push a main · GitFlow: push a develop.
#   validation (ejecutor, vX.Y.Z-dev.N, environment dev) ─ build (runtime ─ IaC values-dev ─ imagen + Trivy + SBOM + firma)
#   ─ deploy dev (+smoke) ─ APIM dev ─ regresión dev
#   TBD: cherry-pick en paralelo del fix fusionado (label cherry-pick*) a las ramas release/* (shared-cherry-pick)
#   Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks corren en workflow-<familia>-pr (PR al día con la rama base + nocturno),
#   no aquí: este pipeline solo empaqueta lo ya verificado.""",
                MS_IN) + validation_job('dev', 'ms') \
    + ms_build_job(E('needs.validation.outputs.tag'), environments='dev', cond=APP_CHANGED) \
    + ms_deploy_job('deploy-dev', 'Deploy dev', 'dev', '[validation, build]', E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_DEV') \
    + api_publish_job('api-dev', 'dev', '[validation, deploy-dev]', f"http://{C('service-name')}.{E('inputs.namespace')}.svc.cluster.local:{E('inputs.service-port')}", E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_DEV') \
    + regression_job('regression-dev', 'Regression dev', 'dev', '[validation, deploy-dev]', 'AZURE_CLIENT_ID_DEV') \
    + CHERRY_PICK_JOB
open(f"{OUT}/{NAMES['aks']}-dev.yml", 'w').write(ms_dev)

# ============================================================ MS RELEASE
REL_EXTRA = (inp('k6-script', 'Script k6 en platform-testing-automation.')
             + inp('k6-profile', 'Perfil de carga (smoke | load | stress | spike).', req=False, default='load')
             + inp('run-performance-on-hotfix', 'Ejecutar pruebas de carga/caos también en hotfix/*.', 'boolean', False, 'false')
             + inp('promote-to-prod', 'TBD: liberar y desplegar a prod en este mismo run tras los gates (con aprobación).', 'boolean', False, 'false'))
ms_rel_in = MS_IN + REL_EXTRA + inp('qa-base-url', 'URL https del servicio en qa (DAST).') \
    + inp('chaos-probe-path', 'Endpoint de negocio a mantener durante el caos.', req=False, default='/actuator/health/readiness') \
    + inp('chaos-experiments', 'Lista JSON de plantillas Litmus.', req=False, default='["experiments/web-api/pod-delete.yaml","experiments/web-api/pod-cpu-hog.yaml","experiments/web-api/pod-network-latency.yaml"]')
ms_rel = header(f"{NAMES['aks']}-release", """# ORQUESTADOR · backend-ms · rama de estabilización -> QA (y prod en TBD).
#   TBD: release/X.Y.Z (promote-to-prod) · GitFlow: release/X.Y.Z | hotfix/X.Y.Z
#   validation (ejecutor, vX.Y.Z-rc.N, environments qa/release) ─ build (runtime ─ IaC values-qa/prod ─ imagen + Trivy + SBOM + firma)
#   ─ tag rc ─ deploy qa (+smoke) ─ APIM qa
#     ─ regresión ─ k6 ─ chaos (Litmus) ─┐
#     ─ DAST ────────────────────────────┴─ gates (Port) ─ [TBD] workflow-backend-ms-aks-prod
#   Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks: en workflow-<familia>-pr (los fixes llegan a release/* por PR).""", ms_rel_in) \
    + validation_job('release', 'ms') \
    + ms_build_job(E('needs.validation.outputs.tag'), environments='qa prod') \
    + tag_rc_job('[validation, build]') \
    + ms_deploy_job('deploy-qa', 'Deploy qa', 'qa', '[validation, tag-rc]', E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_QA') \
    + api_publish_job('api-qa', 'qa', '[validation, deploy-qa]', f"http://{C('service-name')}.{E('inputs.namespace')}.svc.cluster.local:{E('inputs.service-port')}", E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_QA') \
    + regression_job('regression-qa', 'Regression qa', 'qa', '[validation, deploy-qa]', 'AZURE_CLIENT_ID_QA') \
    + perf_job('[validation, regression-qa]') + f"""
  chaos-qa:
    name: Chaos qa
    needs: [validation, performance-qa] # en serie: no mezclar carga y caos; en hotfix se omite junto con k6
    permissions:
      contents: read
      id-token: write
    uses: {wf('chaos-backend-ms')}
    with:
      experiments: {E('inputs.chaos-experiments')}
      service-name: {C('service-name')}
      service-port: {E('inputs.service-port')}
      probe-path: {E('inputs.chaos-probe-path')}
      target-namespace: {E('inputs.namespace')}
      aks-resource-group: {C('aks-resource-group-qa')}
      aks-cluster-name: {C('aks-cluster-name-qa')}
      platform-client-id: {CLIENT_ID}
      chaos-ref: {C('chaos-ref')}
{secrets_block(AZ_NONPROD('AZURE_CLIENT_ID_QA') + PLAT)}""" \
    + dast_job('deploy-qa', E('inputs.qa-base-url')) \
    + gates_job('[validation, deploy-qa, regression-qa, performance-qa, chaos-qa, dast-qa]', ['regression-qa', 'performance-qa', 'chaos-qa', 'dast-qa']) \
    + prod_nested_job(NAMES['aks'], f"""      stack: {E('inputs.stack')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      test-suite: {E('inputs.test-suite')}
      openapi-path: {E('inputs.openapi-path')}
      api-path: {E('inputs.api-path')}
""")
open(f"{OUT}/{NAMES['aks']}-release.yml", 'w').write(ms_rel)

# ============================================================ PROD helpers (ms / fn / mobile)
PROD_COMMON_IN = (inp('rc-tag', 'rc a liberar (vX.Y.Z-rc.N). Vacío = el tag desde el que se ejecutó el workflow.', req=False, default='')
                  + inp('service-name', 'Nombre del servicio (vacío = nombre del repositorio).', req=False, default='')
                  + inp('require-merged-to', 'Rama que debe contener el rc (GitFlow: main). Vacío = no validar.', req=False, default='')
                  + inp('gates-workflow', 'Workflow cuyos gates deben estar en verde para el rc (GitFlow: release.yml).', req=False, default='')
                  + inp('backmerge-to', 'Rama destino del back-merge tras liberar (GitFlow: develop).', req=False, default=''))


def prod_validation(family, stack=True):
    """prod: la validación incluye el release readiness del rc (integrado, gates en verde) → final-tag."""
    return validation_job('prod', family, stack=stack, strategy=False, extra=f"""      rc-tag: {E('inputs.rc-tag')}
      require-merged-to: {E('inputs.require-merged-to')}
      gates-workflow: {E('inputs.gates-workflow')}
""")


def rollback_validation(family, env_expr=None):
    return validation_job('rollback', family, stack=False, strategy=False, extra=f"""      environment: {env_expr or E('inputs.environment')}
      reason: {E('inputs.reason')}
""")


# Tag final DESPUÉS de la aprobación de prod: lo crea el job de deploy de prod (ya aprobado) con la App de plataforma,
# como Release pre-release; publish lo publica (Latest + Port released) solo tras deploy + verificación + smoke.
RELEASE_TAG_WITH = f"""
      release-tag: {E('needs.validation.outputs.final-tag')}
      release-source-rc: {E('needs.validation.outputs.rc-tag')}"""


def release_final_job(kind):
    """Sign-off de QA (environment release) + promoción de la imagen rc -> final. Sin tag ni Release (los crea prod)."""
    reg = f"\n      registry: {C('registry')}" if kind == 'image' else ''
    sec = AZ_NONPROD('AZURE_CLIENT_ID_CI') if kind == 'image' else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]
    return f"""
  release:
    name: Release sign-off
    needs: [validation]
    permissions:
      contents: read
      id-token: write # OIDC Azure (promoción de imagen)
    uses: {wf('platform-release-promote')}
    with:
      tag: {E('needs.validation.outputs.final-tag')}
      source-rc-tag: {E('needs.validation.outputs.rc-tag')}
      service-name: {C('service-name')}
      artifact-kind: {kind}{reg}
{secrets_block(sec)}"""


def publish_job(kind, needs, cond):
    """Publica el GitHub Release (pre-release -> Latest) y registra en Port SOLO si prod quedó verificado."""
    reg = f"\n      registry: {C('registry')}" if kind == 'image' else ''
    return f"""
  publish:
    name: Publish release
    needs: {needs}
    if: {cond}
    permissions:
      contents: read # el Release (pre-release -> Latest) lo publica la App de plataforma
    uses: {wf('platform-release-publish')}
    with:
      tag: {E('needs.validation.outputs.final-tag')}
      source-rc-tag: {E('needs.validation.outputs.rc-tag')}
      service-name: {C('service-name')}
      artifact-kind: {kind}{reg}
      port-enabled: {E("needs.validation.outputs.port-enabled == 'true'")}
      platform-client-id: {CLIENT_ID}
{secrets_block(PLAT + PORT)}"""


PUBLISH_IF_BACKEND = ("always() && needs.deploy-prod.result == 'success' && needs.api-prod.result != 'failure' && needs.api-prod.result != 'cancelled'"
                      if APIM_ENABLED else "needs.deploy-prod.result == 'success'")
PUBLISH_NEEDS_BACKEND = '[validation, deploy-prod, api-prod]' if APIM_ENABLED else '[validation, deploy-prod]'
PUBLISH_IF_MOBILE = ("always() && !contains(needs.*.result, 'failure') && !contains(needs.*.result, 'cancelled')"
                     " && (needs.prod-android.result == 'success' || needs.prod-ios.result == 'success')")


def backmerge_job(needs):
    return f"""
  backmerge:
    name: Back-merge
    needs: {needs}
    if: inputs.backmerge-to != ''
    runs-on: {C('runner')}
    timeout-minutes: 5
    permissions:
      contents: read
    steps:
      # Token de la App: un PR creado con GITHUB_TOKEN no dispara los checks
      - name: Token · repo
        id: token
        uses: actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc # v3.4.0
        with:
          client-id: {CLIENT_ID}
          private-key: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
          owner: {E('github.repository_owner')}
          repositories: {E('github.event.repository.name')}
          permission-contents: read
          permission-pull-requests: write
      - name: Open back-merge PR
        uses: {act('shared/gitflow-backmerge')}
        with:
          github-token: {E('steps.token.outputs.token')}
          release-tag: {E('needs.validation.outputs.final-tag')}
          target-branch: {E('inputs.backmerge-to')}
"""


PROD_HEADER = """#   GitFlow : prod.yml manual (workflow_dispatch) desde el tag del rc o indicando rc-tag; exige rc integrado
#             en main (PR release/* -> main completado) y release.yml en verde para ese commit.
#   TBD     : lo invoca el orquestador de release en el mismo run tras los gates."""

# ============================================================ MS PROD
ms_prod_in = inp('stack', 'java | nodejs | golang.') + PROD_COMMON_IN + inp('namespace', 'Namespace del servicio en AKS.') \
    + inp('service-port', 'Puerto del Service.', 'number', False, '8080') + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default='') \
    + inp('openapi-path', 'Contrato OpenAPI (vacío = sin APIM).', req=False, default='') + inp('api-path', 'Sufijo público en APIM.', req=False, default='')
ms_prod = header(f"{NAMES['aks']}-prod", "# ORQUESTADOR · backend-ms · PRODUCCIÓN de un rc validado.\n" + PROD_HEADER
                 + "\n#   validation (ejecutor del squad, readiness del rc) ─ sign-off release (MISMA imagen, mismo digest) ─ deploy prod (aprobación"
                 + "\n#   -> tag vX.Y.Z + Release pre-release -> canary + smoke) ─ APIM prod ─ publicar Release (Latest) + Port released ─ back-merge",
                 ms_prod_in) + prod_validation('ms') + release_final_job('image') \
    + ms_deploy_job('deploy-prod', 'Deploy prod', 'prod', '[validation, release]', E('needs.validation.outputs.final-tag'), None, release_tag=True) \
    + api_publish_job('api-prod', 'prod', '[validation, deploy-prod]', f"http://{C('service-name')}.{E('inputs.namespace')}.svc.cluster.local:{E('inputs.service-port')}", E('needs.validation.outputs.final-tag'), None) \
    + publish_job('image', PUBLISH_NEEDS_BACKEND, PUBLISH_IF_BACKEND) \
    + backmerge_job('[validation, deploy-prod]')
open(f"{OUT}/{NAMES['aks']}-prod.yml", 'w').write(ms_prod)

# ============================================================ MS ROLLBACK
ms_rb_in = (inp('environment', 'Ambiente a revertir (dev | qa | prod).') + inp('target-version', 'Tag destino (vacío = versión anterior menor desplegada).', req=False, default='')
            + inp('reason', 'Motivo del rollback (incidente / ticket).') + inp('service-name', 'Nombre del servicio (vacío = repositorio).', req=False, default='')
            + inp('namespace', 'Namespace en AKS.') + inp('service-port', 'Puerto del Service.', 'number', False, '8080')
            + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default=''))
ms_rb = header(f"{NAMES['aks']}-rollback", """# ORQUESTADOR · backend-ms · ROLLBACK GitOps.
#   Solo a versiones ya desplegadas en el ambiente (historial de platform-charts); por defecto la anterior MENOR.
#   Argo Rollouts aplica rollbackWindow (sin repetir canary). prod exige la aprobación del environment.""", ms_rb_in) + rollback_validation('ms') + f"""
  resolve:
    name: Resolve version
    needs: validation
    runs-on: {C('runner')}
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      target-tag: {E('steps.history.outputs.target-tag')}
      source-revision: {E('steps.history.outputs.source-revision')}
    steps:
      # Un token para los dos repos: historial en platform-charts y Releases del servicio
      - name: Token · charts
        id: token
        uses: actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc # v3.4.0
        with:
          client-id: {CLIENT_ID}
          private-key: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
          owner: {E('github.repository_owner')}
          repositories: platform-charts,{E('github.event.repository.name')}
          permission-contents: read
      - name: Checkout charts
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          repository: {E('github.repository_owner')}/platform-charts
          token: {E('steps.token.outputs.token')}
          path: platform-charts
          fetch-depth: 0
          persist-credentials: false
      - name: Resolve version
        id: history
        uses: {act('platform-engineering/gitops-history')}
        with:
          gitops-path: platform-charts
          environment: {E('inputs.environment')}
          service-name: {C('service-name')}
          target-version: {E('inputs.target-version')}
          github-token: {E('steps.token.outputs.token')} # prod: descarta versiones con Release sin publicar

  rollback:
    name: Rollback {E('inputs.environment')}
    needs: [validation, resolve]
    permissions:
      contents: read
      id-token: write
    uses: {wf('backend-ms-aks-deploy')}
    with:
      environment: {E('inputs.environment')}
      change-type: rollback
      service-name: {C('service-name')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      image-tag: {E('needs.resolve.outputs.target-tag')}
      source-revision: {E('needs.resolve.outputs.source-revision')}
      test-suite: {E('inputs.test-suite')}
      aks-resource-group: {C('aks-resource-group')}
      aks-cluster-name: {C('aks-cluster-name')}
      platform-client-id: {CLIENT_ID}
      testing-ref: {C('testing-ref')}
      port-enabled: {E("needs.validation.outputs.port-enabled == 'true'")}
    secrets:
      # prod: identidades del GitHub Environment "prod" (con aprobación)
      AZURE_CLIENT_ID: {E("inputs.environment == 'qa' && secrets.AZURE_CLIENT_ID_QA || (inputs.environment == 'dev' && secrets.AZURE_CLIENT_ID_DEV || '')")}
      AZURE_SUBSCRIPTION_ID: {E("inputs.environment != 'prod' && secrets.AZURE_SUBSCRIPTION_ID_NONPROD || ''")}
      AZURE_TENANT_ID: {E('secrets.AZURE_TENANT_ID')}
      PLATFORM_APP_PRIVATE_KEY: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
      PORT_CLIENT_ID: {E('secrets.PORT_CLIENT_ID')}
      PORT_CLIENT_SECRET: {E('secrets.PORT_CLIENT_SECRET')}
"""
open(f"{OUT}/{NAMES['aks']}-rollback.yml", 'w').write(ms_rb)


# ============================================================ MS · OpenShift (OCP) · ESQUELETO
# Mismo build/imagen/seguridad que AKS; el despliegue (backend-ms-ocp-deploy) es un esqueleto que falla con un
# mensaje claro hasta definir el mecanismo. Sin regresión/k6/chaos (port-forward y Litmus son de AKS) ni APIM.
def ocp_deploy_job(jid, env, needs, tag_expr, change='deploy', release_tag=False, cond=None):
    c = f'\n    if: {cond}' if cond else ''
    rel = RELEASE_TAG_WITH if release_tag else ''
    return f"""
  {jid}:
    name: {'Rollback' if change == 'rollback' else 'Deploy'} {env}
    needs: {needs}{c}
    permissions:
      contents: read
    uses: {wf('backend-ms-ocp-deploy')}
    with:
      environment: {env}
      change-type: {change}
      service-name: {C('service-name')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      image-tag: {tag_expr}
      registry: {C('registry')}
      test-suite: {E('inputs.test-suite')}{rel}
    secrets:
      OCP_TOKEN: {E('secrets.OCP_TOKEN')}
"""


OCP_NOTE = "\n#   ESQUELETO: el despliegue en OCP (backend-ms-ocp-deploy) falla a propósito hasta definir el mecanismo."
OCP_IN = MS_IN.replace('Namespace del servicio en AKS.', 'Proyecto (namespace) del servicio en OCP.')
ocp_dev = header(f"{NAMES['ocp']}-dev", """# ORQUESTADOR · backend-ms (Java | Node.js | Go en OpenShift) · integración + DESARROLLO.
#   validation (ejecutor, vX.Y.Z-dev.N, environment dev) ─ build (runtime ─ IaC values-dev ─ imagen + Trivy + SBOM + firma) ─ deploy dev (OCP)
#   TBD: cherry-pick en paralelo del fix fusionado (label cherry-pick*) a las ramas release/* (shared-cherry-pick)""" + OCP_NOTE, OCP_IN) \
    + validation_job('dev', 'ms') \
    + ms_build_job(E('needs.validation.outputs.tag'), environments='dev', cond=APP_CHANGED, target='ocp') \
    + ocp_deploy_job('deploy-dev', 'dev', '[validation, build]', E('needs.validation.outputs.tag')) \
    + CHERRY_PICK_JOB
open(f"{OUT}/{NAMES['ocp']}-dev.yml", 'w').write(ocp_dev)

ocp_rel_in = OCP_IN + inp('promote-to-prod', 'TBD: liberar y desplegar a prod en este mismo run tras los gates (con aprobación).', 'boolean', False, 'false') \
    + inp('qa-base-url', 'URL https del servicio en qa (DAST).')
ocp_rel = header(f"{NAMES['ocp']}-release", """# ORQUESTADOR · backend-ms en OpenShift · rama de estabilización -> QA (y prod en TBD).
#   validation (vX.Y.Z-rc.N) ─ build (imagen + SBOM + firma) ─ tag rc ─ deploy qa (OCP) ─ DAST ─ gates ─ [TBD] prod
#   Pendiente en OCP: regresión, k6 y chaos (hoy dependen de AKS).""" + OCP_NOTE, ocp_rel_in) \
    + validation_job('release', 'ms') \
    + ms_build_job(E('needs.validation.outputs.tag'), environments='qa prod', target='ocp') \
    + tag_rc_job('[validation, build]') \
    + ocp_deploy_job('deploy-qa', 'qa', '[validation, tag-rc]', E('needs.validation.outputs.tag')) \
    + dast_job('deploy-qa', E('inputs.qa-base-url')) \
    + gates_job('[validation, deploy-qa, dast-qa]', ['dast-qa']) \
    + prod_nested_job(NAMES['ocp'], f"""      stack: {E('inputs.stack')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      test-suite: {E('inputs.test-suite')}
""")
open(f"{OUT}/{NAMES['ocp']}-release.yml", 'w').write(ocp_rel)

ocp_prod_in = inp('stack', 'java | nodejs | golang.') + PROD_COMMON_IN + inp('namespace', 'Proyecto (namespace) del servicio en OCP.') \
    + inp('service-port', 'Puerto del Service.', 'number', False, '8080') + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default='')
ocp_prod = header(f"{NAMES['ocp']}-prod", "# ORQUESTADOR · backend-ms en OpenShift · PRODUCCIÓN de un rc validado.\n" + PROD_HEADER
                  + "\n#   validation (readiness del rc) ─ sign-off release (MISMA imagen) ─ deploy prod (OCP, aprobación) ─ publicar Release ─ back-merge"
                  + OCP_NOTE, ocp_prod_in) + prod_validation('ms') + release_final_job('image') \
    + ocp_deploy_job('deploy-prod', 'prod', '[validation, release]', E('needs.validation.outputs.final-tag'), release_tag=True) \
    + publish_job('image', '[validation, deploy-prod]', "needs.deploy-prod.result == 'success'") \
    + backmerge_job('[validation, deploy-prod]')
open(f"{OUT}/{NAMES['ocp']}-prod.yml", 'w').write(ocp_prod)

ocp_rb_in = (inp('environment', 'Ambiente a revertir (dev | qa | prod).') + inp('target-version', 'Tag destino ya desplegado antes (vX.Y.Z o rc/dev).')
             + inp('reason', 'Motivo del rollback (incidente / ticket).') + inp('service-name', 'Nombre del servicio (vacío = repositorio).', req=False, default='')
             + inp('namespace', 'Proyecto (namespace) en OCP.') + inp('service-port', 'Puerto del Service.', 'number', False, '8080')
             + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default=''))
ocp_rb = header(f"{NAMES['ocp']}-rollback", """# ORQUESTADOR · backend-ms en OpenShift · ROLLBACK a un tag indicado. prod exige la aprobación del environment.""" + OCP_NOTE,
                ocp_rb_in) + rollback_validation('ms') \
    + ocp_deploy_job('rollback', E('inputs.environment'), 'validation', E('inputs.target-version'), change='rollback')
open(f"{OUT}/{NAMES['ocp']}-rollback.yml", 'w').write(ocp_rb)


# ============================================================ FN (Azure Functions · Python)
def fn_deploy_job(jid, env, needs, version_expr, source, client, change='deploy', cond=None, release_tag=False):
    c = f'\n    if: {cond}' if cond else ''
    rel = RELEASE_TAG_WITH if release_tag else ''
    sec = (AZ_NONPROD(client) if client else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]) + PLAT + PORT
    return f"""
  {jid}:
    name: {'Rollback' if change == 'rollback' else 'Deploy'} {env}
    needs: {needs}{c}
    permissions:
      contents: read
      id-token: write
    uses: {wf('backend-fun-deploy')}
    with:
      environment: {env}
      service-name: {C('service-name')}
      version: {version_expr}
      package-source: {source}
      change-type: {change}
      resource-group: {C('func-resource-group-' + env) if env != E('inputs.environment') else C('func-resource-group')}
      test-suite: {E('inputs.test-suite')}
      platform-client-id: {CLIENT_ID}
      testing-ref: {C('testing-ref')}{rel}
      port-enabled: {E("needs.validation.outputs.port-enabled == 'true'")}
{secrets_block(sec)}"""


FN_IN = (inp('stack', 'Stack de la función (python).', req=False, default='python') + COMMON_SVC_IN
         + inp('python-version', 'Runtime de Python (3.11 | 3.12 | 3.13).', req=False, default='3.12')
         + inp('test-suite', 'Carpeta de features Karate (vacío = service-name).', req=False, default='')
         + inp('openapi-path', 'Contrato OpenAPI a publicar en APIM (vacío = no se publica).', req=False, default='')
         + inp('api-path', 'Sufijo público en APIM.', req=False, default=''))


def fn_build_job(version_expr, cond=None):
    """Solo paquete: pruebas, Sonar y pip-audit ya corrieron en workflow-backend-fun-pr."""
    c = f'\n    if: {cond}' if cond else ''
    return f"""
  build:
    name: Build
    needs: validation{c}
    permissions:
      contents: read
      pull-requests: read
    uses: {wf('backend-fun-build')}
    with:
      version: {version_expr}
      runner: {C('runner')}
      python-version: {E('inputs.python-version')}
      pip-index-url: {C('nexus-pypi-url')}
"""


fn_dev = header(f"{NAMES['fn']}-dev", """# ORQUESTADOR · backend-fun (Azure Functions · Python) · integración + DESARROLLO.
#   validation (ejecutor, vX.Y.Z-dev.N, environment dev) ─ build (zip Run-From-Package) ─ deploy func-<servicio>-dev (+smoke) ─ APIM dev ─ regresión dev
#   TBD: cherry-pick en paralelo del fix fusionado (label cherry-pick*) a las ramas release/* (shared-cherry-pick)
#   Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks: en workflow-<familia>-pr (PR al día con la rama base + nocturno), no aquí.""", FN_IN) \
    + validation_job('dev', 'fn') \
    + fn_build_job(E('needs.validation.outputs.tag'), cond=APP_CHANGED) \
    + fn_deploy_job('deploy-dev', 'dev', '[validation, build]', E('needs.validation.outputs.tag'), 'artifact', 'AZURE_CLIENT_ID_DEV') \
    + api_publish_job('api-dev', 'dev', '[validation, deploy-dev]', E('needs.deploy-dev.outputs.url'), E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_DEV') \
    + regression_job('regression-dev', 'Regression dev', 'dev', '[validation, deploy-dev]', 'AZURE_CLIENT_ID_DEV', 'url', E('needs.deploy-dev.outputs.url'), function_app=True) \
    + CHERRY_PICK_JOB
open(f"{OUT}/{NAMES['fn']}-dev.yml", 'w').write(fn_dev)

fn_rel_in = FN_IN + REL_EXTRA
fn_rel = header(f"{NAMES['fn']}-release", """# ORQUESTADOR · backend-fun · rama de estabilización -> QA (y prod en TBD).
#   validation (ejecutor, vX.Y.Z-rc.N, environments qa/release) ─ build (zip) ─ tag rc (pre-release con el zip) ─ deploy qa (+smoke) ─ APIM qa
#   ─ regresión ─ k6 (k6-operator en AKS qa contra la Function) ─ DAST ─ gates ─ [TBD] workflow-backend-fun-prod
#   (Chaos Litmus no aplica a PaaS; resiliencia de Functions: Azure Chaos Studio, fuera de este pipeline)
#   Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks: en workflow-<familia>-pr (PR al día con la rama base + nocturno), no aquí.""", fn_rel_in) \
    + validation_job('release', 'fn') \
    + fn_build_job(E('needs.validation.outputs.tag')) \
    + tag_rc_job('[validation, build]', 'function-package', 'assets') \
    + fn_deploy_job('deploy-qa', 'qa', '[validation, tag-rc]', E('needs.validation.outputs.tag'), 'artifact', 'AZURE_CLIENT_ID_QA') \
    + api_publish_job('api-qa', 'qa', '[validation, deploy-qa]', E('needs.deploy-qa.outputs.url'), E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_QA') \
    + regression_job('regression-qa', 'Regression qa', 'qa', '[validation, deploy-qa]', 'AZURE_CLIENT_ID_QA', 'url', E('needs.deploy-qa.outputs.url'), function_app=True) \
    + perf_job('[validation, deploy-qa, regression-qa]', E('needs.deploy-qa.outputs.url')) \
    + dast_job('deploy-qa', E('needs.deploy-qa.outputs.url')) \
    + gates_job('[validation, deploy-qa, regression-qa, performance-qa, dast-qa]', ['regression-qa', 'performance-qa', 'dast-qa']) \
    + prod_nested_job(NAMES['fn'], f"""      test-suite: {E('inputs.test-suite')}
      openapi-path: {E('inputs.openapi-path')}
      api-path: {E('inputs.api-path')}
""")
open(f"{OUT}/{NAMES['fn']}-release.yml", 'w').write(fn_rel)

fn_prod_in = PROD_COMMON_IN + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default='') \
    + inp('openapi-path', 'Contrato OpenAPI (vacío = sin APIM).', req=False, default='') + inp('api-path', 'Sufijo público en APIM.', req=False, default='')
fn_prod = header(f"{NAMES['fn']}-prod", "# ORQUESTADOR · backend-fun · PRODUCCIÓN de un rc validado.\n" + PROD_HEADER
                 + "\n#   validation (ejecutor del squad, readiness del rc) ─ sign-off release ─ deploy prod (aprobación -> tag vX.Y.Z + Release pre-release con el MISMO zip"
                 + "\n#   del rc, sha256 verificado -> slot staging + smoke -> swap) ─ APIM ─ publicar Release (Latest) + Port released ─ back-merge",
                 fn_prod_in) + prod_validation('fn', stack=False) + release_final_job('assets') \
    + fn_deploy_job('deploy-prod', 'prod', '[validation, release]', E('needs.validation.outputs.final-tag'), 'release', None, release_tag=True) \
    + api_publish_job('api-prod', 'prod', '[validation, deploy-prod]', E('needs.deploy-prod.outputs.url'), E('needs.validation.outputs.final-tag'), None) \
    + publish_job('assets', PUBLISH_NEEDS_BACKEND, PUBLISH_IF_BACKEND) \
    + backmerge_job('[validation, deploy-prod]')
open(f"{OUT}/{NAMES['fn']}-prod.yml", 'w').write(fn_prod)

fn_rb_in = (inp('environment', 'Ambiente a revertir (dev | qa | prod).') + inp('target-version', 'Tag liberado a redesplegar (vacío en prod = swap inmediato a la versión anterior).', req=False, default='')
            + inp('reason', 'Motivo del rollback (incidente / ticket).') + inp('service-name', 'Nombre del servicio (vacío = repositorio).', req=False, default='')
            + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default=''))
fn_rb = header(f"{NAMES['fn']}-rollback", """# ORQUESTADOR · backend-fun · ROLLBACK.
#   prod sin versión -> swap inverso de slots (inmediato: la versión anterior quedó en staging).
#   con versión      -> redeploy del zip del GitHub Release de ese tag (rc en dev/qa, final en prod).""", fn_rb_in) + rollback_validation('fn') + f"""
  resolve:
    name: Resolve mode
    needs: validation
    runs-on: {C('runner')}
    timeout-minutes: 3
    permissions:
      contents: read
    outputs:
      source: {E('steps.v.outputs.source')}
    steps:
      - name: Token · read release
        id: read-token
        uses: actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc # v3.4.0
        with:
          client-id: {CLIENT_ID}
          private-key: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
          owner: {E('github.repository_owner')}
          repositories: {E('github.event.repository.name')}
          permission-contents: read
      - name: GitHub API client
        uses: {act('shared/github-api')}
      - name: Resolve mode
        id: v
        env:
          ENVIRONMENT: {E('inputs.environment')}
          TARGET: {E('inputs.target-version')}
          GH_TOKEN: {E('steps.read-token.outputs.token')}
          REPO: {E('github.repository')}
        run: |
          set -euo pipefail
          if [[ -z "$TARGET" ]]; then
            [[ "$ENVIRONMENT" == "prod" ]] || {{ echo "::error::En $ENVIRONMENT indica target-version (no hay slots)"; exit 1; }}
            SOURCE=swap
          else
            github_api() {{ bash "$GITHUB_API_SH" "$@"; }}
            PRE=$(github_api release view "$TARGET" --repo "$REPO" --jq '.prerelease or .draft') || PRE=missing
            [[ "$PRE" != "missing" ]] || {{ echo "::error::$TARGET no tiene GitHub Release con paquete"; exit 1; }}
            # prod: solo versiones liberadas (Release publicado tras verificar prod), nunca un despliegue fallido
            [[ "$ENVIRONMENT" != "prod" || "$PRE" == "false" ]] || {{ echo "::error::$TARGET no tiene un Release publicado: su despliegue a prod nunca se verificó"; exit 1; }}
            SOURCE=release
          fi
          echo "source=$SOURCE" >> "$GITHUB_OUTPUT"
          echo "### Rollback $ENVIRONMENT: $SOURCE ${{TARGET:-swap}}" >> "$GITHUB_STEP_SUMMARY"
""" + fn_deploy_job('rollback', E('inputs.environment'), '[validation, resolve]', E("inputs.target-version || 'swap'"), E('needs.resolve.outputs.source'), None, 'rollback').replace(
    f"""    secrets:
      AZURE_TENANT_ID""", f"""    secrets:
      AZURE_CLIENT_ID: {E("inputs.environment == 'qa' && secrets.AZURE_CLIENT_ID_QA || (inputs.environment == 'dev' && secrets.AZURE_CLIENT_ID_DEV || '')")}
      AZURE_SUBSCRIPTION_ID: {E("inputs.environment != 'prod' && secrets.AZURE_SUBSCRIPTION_ID_NONPROD || ''")}
      AZURE_TENANT_ID""")
open(f"{OUT}/{NAMES['fn']}-rollback.yml", 'w').write(fn_rb)

# ============================================================ MOBILE (un orquestador por plataforma)
SIGN_SECRETS = {'android': ['ANDROID_KEYSTORE_BASE64', 'ANDROID_KEYSTORE_PASSWORD', 'ANDROID_KEY_ALIAS', 'ANDROID_KEY_PASSWORD'],
                'ios': ['IOS_DIST_CERT_P12_BASE64', 'IOS_DIST_CERT_PASSWORD', 'IOS_APPSTORE_PROFILE_BASE64', 'IOS_ADHOC_PROFILE_BASE64']}
STORE_SECRETS = {'android': ['PLAY_SERVICE_ACCOUNT_JSON'],
                 'ios': ['APPSTORE_API_KEY_ID', 'APPSTORE_API_ISSUER_ID', 'APPSTORE_API_KEY_P8_BASE64']}
MOBILE_PLATFORMS = {'android': ['android'], 'ios': ['ios'], 'react-native': ['android', 'ios']}
BUNDLE = {'android': 'inputs.android-package', 'ios': 'inputs.ios-bundle-id'}


def mob_in(plats):
    s = COMMON_SVC_IN + inp('dynatrace-app-id', 'Application ID de la app en Dynatrace (vacío = no sube símbolos).', req=False, default='')
    if 'android' in plats:
        s += inp('android-package', 'applicationId Android.', req=False, default='') \
            + inp('firebase-app-id-android', 'Firebase App ID Android.', req=False, default='')
    if 'ios' in plats:
        s += inp('ios-bundle-id', 'Bundle identifier iOS.', req=False, default='') \
            + inp('apple-team-id', 'Apple Team ID.', req=False, default='') \
            + inp('ios-scheme', 'Scheme de Xcode.', req=False, default='App') \
            + inp('firebase-app-id-ios', 'Firebase App ID iOS.', req=False, default='')
    return s


def mobile_build_job(platform, framework, cond=None):
    c = f'\n    if: {cond}' if cond else ''
    ios = (f"\n      apple-team-id: {E('inputs.apple-team-id')}\n      ios-scheme: {E('inputs.ios-scheme')}\n      macos-runner: {C('macos-runner')}"
           f"\n      app-name: {C('service-name')}\n      dss-client-url: {C('dynatrace-dssclient-url')}\n      dss-client-sha256: {C('dynatrace-dssclient-sha256')}") if platform == 'ios' else ''
    return f"""
  build-{platform}:
    name: Build {platform}
    needs: validation{c}
    permissions:
      contents: read
    uses: {wf(f'mobile-{platform}-package')}
    with:
      framework: {framework}
      version-name: {E('needs.validation.outputs.version')}
      build-number: {E('needs.validation.outputs.build-number')}
      bundle-id: {E(BUNDLE[platform])}
      dynatrace-app-id: {E('inputs.dynatrace-app-id')}
      dynatrace-url: {C('dynatrace-url')}{ios}
{secrets_block([(s, s) for s in SIGN_SECRETS[platform] + ['DYNATRACE_API_TOKEN']])}"""


def mobile_distribute_job(platform, stage, needs, build_expr="needs.validation.outputs.build-number", version_expr='needs.validation.outputs.version', binaries=True, firebase=True, release_tag=False, extra=''):
    rel = f"\n      platform-client-id: {CLIENT_ID}{RELEASE_TAG_WITH}" if release_tag else ''
    fb = E(f'inputs.firebase-app-id-{platform}')
    b = f"\n      binaries-artifact: mobile-{platform}" if binaries else ''
    fbl = f"\n      firebase-app-id: {fb}\n      gcp-wif-provider: {C('gcp-wif-provider')}\n      gcp-service-account: {C('gcp-service-account')}" if firebase else ''
    return f"""
  {stage}-{platform}:
    name: Distribute {stage} {platform}
    needs: {needs}
    permissions:
      contents: read
      id-token: write
      actions: read
    uses: {wf(f'mobile-{platform}-distribute')}
    with:
      stage: {stage}
      service-name: {C('service-name')}
      bundle-id: {E(BUNDLE[platform])}
      version-name: {E(version_expr)}
      build-number: {E(build_expr)}{b}{fbl}{rel}{extra}
      port-enabled: {E("needs.validation.outputs.port-enabled == 'true'")}
{secrets_block([(s, s) for s in STORE_SECRETS[platform]] + (KOBITON if stage in ('dev', 'qa') else []) + (PLAT if release_tag else []) + PORT)}"""


KOBITON = [('KOBITON_USERNAME', 'KOBITON_USERNAME'), ('KOBITON_API_KEY', 'KOBITON_API_KEY')]


def kobiton_job(platform):
    return f"""
  e2e-{platform}:
    name: E2E {platform}
    needs: [validation, qa-{platform}]
    permissions:
      contents: read
    uses: {wf(f'testing-mobile-{platform}')}
    with:
      kobiton-app: {E(f'needs.qa-{platform}.outputs.kobiton-app')}
      suite: {E('inputs.kobiton-suite')}
      platform-client-id: {CLIENT_ID}
      testing-ref: {C('testing-ref')}
{secrets_block(KOBITON + PLAT)}"""


def halt_job(platform, multi):
    """Rollback móvil: un job por plataforma (uses no puede ser dinámico); en react-native solo corre el de inputs.platform."""
    cond = f"\n    if: inputs.platform == '{platform}'" if multi else ''
    return f"""
  halt-{platform}:
    name: Halt rollout {platform}
    needs: [validation, resolve]{cond}
    permissions:
      contents: read
      id-token: write
      actions: read
    uses: {wf(f'mobile-{platform}-distribute')}
    with:
      stage: halt
      service-name: {C('service-name')}
      bundle-id: {E(BUNDLE[platform])}
      version-name: {E('inputs.version')}
      build-number: {E('needs.resolve.outputs.build-number')}
      port-enabled: {E("needs.validation.outputs.port-enabled == 'true'")}
{secrets_block([(s, s) for s in STORE_SECRETS[platform]] + PORT)}"""


def gen_mobile(stack):
    N, plats = NAMES[stack], MOBILE_PLATFORMS[stack]
    framework = 'react-native' if stack == 'react-native' else 'native'
    label = {'android': 'Android nativo', 'ios': 'iOS nativo', 'react-native': 'React Native (Android + iOS)'}[stack]
    has_android, has_ios = 'android' in plats, 'ios' in plats
    IN = mob_in(plats)

    # ---- PR
    ios_test = f"\n      ios-scheme: {E('inputs.ios-scheme')}\n      macos-runner: {C('macos-runner')}" if stack == 'ios' else ''
    sec_with = f"      ios-scheme: {E('inputs.ios-scheme')}\n      macos-runner: {C('macos-runner')}\n" if stack == 'ios' else ''
    pr_in = PR_COMMON_IN + (inp('ios-scheme', 'Scheme de Xcode con pruebas.', req=False, default='App') if stack == 'ios' else '')
    pr = header(f'{N}-pr', f"# ORQUESTADOR · Verificación de código de mobile · {label}.\n" + PR_HEAD
                + f"#   quality ............ pruebas + cobertura + Sonar (quality-mobile-{stack})\n"
                + f"#   security ........... CodeQL (compilando el proyecto nativo) + mobsfscan + SCA (security-mobile-{stack})\n" + PR_TAIL, pr_in) \
        + validation_job('pr', 'mobile', stack=stack) + PR_LINT_JOB + f"""
  quality:
    name: Quality
    needs: validation
    if: {APP_CHANGED}
    permissions:
      contents: read
      pull-requests: read
    uses: {wf(f'quality-mobile-{stack}')}
    with:{ios_test}
      sonar-host-url: {C('sonar-host-url')}
      sonar-project-key: {C('sonar-project-key')}
{secrets_block(SONAR)}""" + security_job(f'security-mobile-{stack}', sec_with, 'write' if stack == 'android' else 'read') \
        + pr_gate_job(['validation', 'pr-lint', 'quality', 'security'])
    open(f'{OUT}/{N}-pr.yml', 'w').write(pr)

    # ---- DEV
    dev = header(f'{N}-dev', f"""# ORQUESTADOR · mobile · {label} · integración + DESARROLLO.
#   validation (ejecutor, X.Y.Z + build number, environment dev) ─ build firmado + símbolos a Dynatrace ─ Firebase App Distribution (dev-team)
#   TBD: cherry-pick en paralelo del fix fusionado (label cherry-pick*) a las ramas release/* (shared-cherry-pick)
#   Pruebas, cobertura, SonarQube, CodeQL/SCA, mobsfscan y gitleaks: en {N}-pr, no aquí.""", IN) \
        + validation_job('dev', 'mobile', stack=stack) \
        + ''.join(mobile_build_job(p, framework, APP_CHANGED) for p in plats) \
        + ''.join(mobile_distribute_job(p, 'dev', f'[validation, build-{p}]') for p in plats) \
        + CHERRY_PICK_JOB
    open(f'{OUT}/{N}-dev.yml', 'w').write(dev)

    # ---- RELEASE
    rel_in = IN + inp('kobiton-suite', 'Suite E2E en platform-testing-automation/mobile.') \
        + inp('promote-to-prod', 'TBD: promover a stores en este mismo run tras los gates (con aprobación).', 'boolean', False, 'false') \
        + (inp('play-rollout', 'Fracción inicial del rollout en Google Play (0.01-1.0).', req=False, default='0.1') if has_android else '')
    builds = ', '.join(f'build-{p}' for p in plats)
    gate_needs = ', '.join(['validation', 'tag-rc'] + [f'qa-{p}' for p in plats] + [f'e2e-{p}' for p in plats])
    nested = (f"      android-package: {E('inputs.android-package')}\n      play-rollout: {E('inputs.play-rollout')}\n" if has_android else '') \
        + (f"      ios-bundle-id: {E('inputs.ios-bundle-id')}\n" if has_ios else '')
    rel = header(f'{N}-release', f"""# ORQUESTADOR · mobile · {label} · rama de estabilización -> QA (y stores en TBD).
#   validation (rc + build number, environments qa/release) ─ build firmado + símbolos a Dynatrace ─ tag rc (pre-release con binarios)
#   ─ {' + '.join(['Play internal' if p == 'android' else 'TestFlight' for p in plats])} + Firebase qa-team + Kobiton ─ E2E Kobiton ─ gates ─ [TBD] {N}-prod""", rel_in) \
        + validation_job('release', 'mobile', stack=stack) \
        + ''.join(mobile_build_job(p, framework) for p in plats) + f"""
  tag-rc:
    name: Tag RC
    needs: [validation, {builds}]
    permissions:
      contents: read
      actions: read # binarios del run (el tag y el pre-release los crea la App de plataforma)
    uses: {wf('platform-release-rc')}
    with:
      tag: {E('needs.validation.outputs.tag')}
      assets-artifact: mobile-*
      platform-client-id: {CLIENT_ID}
{secrets_block(PLAT)}""" + ''.join(mobile_distribute_job(p, 'qa', '[validation, tag-rc]') for p in plats) \
        + ''.join(kobiton_job(p) for p in plats) + f"""
  gates:
    name: QA gates
    if: always() && needs.tag-rc.result == 'success'
    needs: [{gate_needs}]
    runs-on: {C('runner')}
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      passed: {E('steps.eval.outputs.passed')}
    steps:
      - name: Evaluate gates
        id: eval
        env:
          NEEDS: {E('toJSON(needs)')}
        run: |
          set -euo pipefail
          echo "$NEEDS" | jq -r 'to_entries[] | "| \\(.key) | \\(.value.result) |"' >> "$GITHUB_STEP_SUMMARY"
          if echo "$NEEDS" | jq -e '[.[].result] | all(. == "success")' >/dev/null; then P=true; else P=false; fi
          echo "passed=$P" >> "$GITHUB_OUTPUT"
          [[ "$P" == "true" ]] || {{ echo "::error::Gates de qa no aprobados"; exit 1; }}
""" + prod_nested_job(N, nested)
    open(f'{OUT}/{N}-release.yml', 'w').write(rel)

    # ---- PROD
    prod_in = PROD_COMMON_IN \
        + (inp('android-package', 'applicationId Android.', req=False, default='')
           + inp('play-rollout', 'Fracción inicial del rollout en Google Play (0.01-1.0).', req=False, default='0.1') if has_android else '') \
        + (inp('ios-bundle-id', 'Bundle identifier iOS.', req=False, default='') if has_ios else '')
    prod_jobs = ', '.join(f'prod-{p}' for p in plats)
    publish_if = PUBLISH_IF_MOBILE if len(plats) > 1 else f"needs.prod-{plats[0]}.result == 'success'"
    bi_out = ''.join(f"\n      {p}: {E(f'steps.bi.outputs.{p}')}" for p in plats)
    prod = header(f'{N}-prod', f"# ORQUESTADOR · mobile · {label} · PRODUCCIÓN (stores) de un rc validado: se promueve el MISMO build.\n" + PROD_HEADER
                  + "\n#   validation (readiness del rc) ─ sign-off release ─ "
                  + ' · '.join(['Play: internal -> production (rollout escalonado)' if p == 'android' else 'App Store: revisión + phased release' for p in plats])
                  + "\n#   (tras la aprobación de prod: tag vX.Y.Z + Release pre-release con los assets del rc) ─ publicar Release (Latest) ─ back-merge",
                  prod_in) + prod_validation('mobile', stack=stack) + release_final_job('assets') + f"""
  build-info:
    name: Read RC builds
    needs: validation
    runs-on: {C('runner')}
    timeout-minutes: 3
    permissions:
      contents: read
    outputs:{bi_out}
    steps:
      - name: Token · read release
        id: read-token
        uses: actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc # v3.4.0
        with:
          client-id: {CLIENT_ID}
          private-key: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
          owner: {E('github.repository_owner')}
          repositories: {E('github.event.repository.name')}
          permission-contents: read
      - name: GitHub API client
        uses: {act('shared/github-api')}
      - name: Read RC build info
        id: bi
        env:
          GH_TOKEN: {E('steps.read-token.outputs.token')}
          RC: {E('needs.validation.outputs.rc-tag')}
          REPO: {E('github.repository')}
        run: |
          set -euo pipefail
          github_api() {{ bash "$GITHUB_API_SH" "$@"; }}
          github_api release download "$RC" --repo "$REPO" --pattern 'build-info-*.json' --dir bi
          for p in {' '.join(plats)}; do
            [[ -f "bi/build-info-$p.json" ]] || {{ echo "::error::El rc $RC no tiene build-info-$p.json"; exit 1; }}
            echo "$p=$(jq -r .buildNumber "bi/build-info-$p.json")" >> "$GITHUB_OUTPUT"
          done
""" + ''.join(mobile_distribute_job(p, 'prod', '[validation, release, build-info]', f'needs.build-info.outputs.{p}', 'needs.validation.outputs.version',
                                    False, False, release_tag=True, extra=(f"\n      play-rollout: {E('inputs.play-rollout')}" if p == 'android' else ''))
              for p in plats) \
        + publish_job('assets', f'[validation, {prod_jobs}]', publish_if) \
        + backmerge_job(f'[validation, {prod_jobs}]').replace("    if: inputs.backmerge-to != ''",
                                                             "    if: always() && inputs.backmerge-to != '' && !contains(needs.*.result, 'failure')")
    open(f'{OUT}/{N}-prod.yml', 'w').write(prod)

    # ---- ROLLBACK (halt del rollout en la store)
    multi = len(plats) > 1
    plat_expr = E('inputs.platform') if multi else plats[0]
    rb_in = (inp('platform', 'Plataforma (android | ios).') if multi else '') + inp('version', 'Versión en producción a detener (X.Y.Z).') \
        + inp('reason', 'Motivo (incidente / ticket).') + inp('service-name', 'Nombre de la app (vacío = repositorio).', req=False, default='') \
        + (inp('android-package', 'applicationId Android.', req=False, default='') if has_android else '') \
        + (inp('ios-bundle-id', 'Bundle identifier iOS.', req=False, default='') if has_ios else '')
    rb = header(f'{N}-rollback', f"""# ORQUESTADOR · mobile · {label} · "ROLLBACK" en stores.
#   Las apps instaladas no se pueden revertir: se DETIENE la exposición de la versión defectuosa
#   (Play: halt del rollout escalonado · App Store: pausa del phased release) y se corrige con un hotfix (nuevo build).
#   Mitigación inmediata recomendada: feature flags / remote config para apagar la funcionalidad afectada.""", rb_in) \
        + rollback_validation('mobile', 'prod') + f"""
  resolve:
    name: Resolve prod build
    needs: validation
    runs-on: {C('runner')}
    timeout-minutes: 3
    permissions:
      contents: read
    outputs:
      build-number: {E('steps.r.outputs.build')}
    steps:
      - name: Token · read release
        id: read-token
        uses: actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc # v3.4.0
        with:
          client-id: {CLIENT_ID}
          private-key: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
          owner: {E('github.repository_owner')}
          repositories: {E('github.event.repository.name')}
          permission-contents: read
      - name: GitHub API client
        uses: {act('shared/github-api')}
      - name: Read prod build info
        id: r
        env:
          GH_TOKEN: {E('steps.read-token.outputs.token')}
          VERSION: {E('inputs.version')}
          PLATFORM: {plat_expr}
          REPO: {E('github.repository')}
        run: |
          set -euo pipefail
          [[ "$VERSION" =~ ^[0-9]+\\.[0-9]+\\.[0-9]+$ ]] || {{ echo "::error::version debe ser X.Y.Z"; exit 1; }}
          [[ "$PLATFORM" =~ ^(android|ios)$ ]] || {{ echo "::error::platform inválida"; exit 1; }}
          github_api() {{ bash "$GITHUB_API_SH" "$@"; }}
          github_api release download "v$VERSION" --repo "$REPO" --pattern "build-info-$PLATFORM.json" --dir bi
          echo "build=$(jq -r .buildNumber "bi/build-info-$PLATFORM.json")" >> "$GITHUB_OUTPUT"
          echo "### Halt $PLATFORM v$VERSION" >> "$GITHUB_STEP_SUMMARY"
""" + ''.join(halt_job(p, multi) for p in plats)
    open(f'{OUT}/{N}-rollback.yml', 'w').write(rb)


# ============================================================ library (GitHub Packages · solo TBD)
NAMES['lib'] = 'workflow-library'
LIB_REG = E("inputs.stack == 'maven' && needs.validation.outputs.nexus-maven-url || (inputs.stack == 'npm' && needs.validation.outputs.nexus-npm-url || '')")
LIB_BS = inp('branching-strategy', 'Estrategia de ramas: las librerías solo soportan tbd.', req=False, default='tbd')
LIB_TOOL_IN = (inp('working-directory', 'Directorio del proyecto (pom.xml, settings.gradle[.kts] o package.json).', req=False, default='.')
               + inp('java-version', 'maven | gradle: versión LTS de Java (17 | 21 | 25).', req=False, default='17')
               + inp('node-version', 'npm: versión LTS de Node.js (22 | 24).', req=False, default='24'))
LIB_STACK_IN = inp('stack', 'Ecosistema de la librería (maven | gradle | npm).')
LIB_IN = LIB_STACK_IN + LIB_BS + inp('service-name', 'Nombre de la librería (vacío = nombre del repositorio).', req=False, default='') + LIB_TOOL_IN
LIB_TOOL_WITH = f"""      working-directory: {E('inputs.working-directory')}
      java-version: {E('inputs.java-version')}
      node-version: {E('inputs.node-version')}
      runner: {C('runner')}
      registry-url: {LIB_REG}
"""


def lib_publish_job(jid, name, stage, needs, tag_expr, cond=None, rc_expr=None):
    c = f'\n    if: {cond}' if cond else ''
    rel = f"      release-source-rc: {rc_expr}\n      platform-client-id: {CLIENT_ID}\n" if rc_expr else ''
    return f"""
  {jid}:
    name: {name}
    needs: {needs}{c}
    permissions:
      contents: read
      packages: write
    uses: {wf('library-publish')}
    with:
      stage: {stage}
      stack: {E('inputs.stack')}
      tag: {tag_expr}
{rel}{LIB_TOOL_WITH}{secrets_block(NEXUS + (PLAT if rc_expr else []))}"""


LIB_QUALITY_JOB = f"""
  quality:
    name: Quality
    needs: validation
    if: {APP_CHANGED}
    permissions:
      contents: read
      pull-requests: read
    uses: {wf('quality-library')}
    with:
      stack: {E('inputs.stack')}
{LIB_TOOL_WITH}      sonar-host-url: {C('sonar-host-url')}
      sonar-project-key: {C('sonar-project-key')}
{secrets_block(SONAR + NEXUS)}"""

LIB_PR_IN = LIB_STACK_IN + LIB_TOOL_IN + PR_COMMON_IN.replace(
    inp('branching-strategy', 'Estrategia de ramas (tbd | gitflow).'), LIB_BS)
assert 'gitflow' not in LIB_PR_IN
lib_pr = header(f"{NAMES['lib']}-pr",
                "# ORQUESTADOR · Verificación de código de librerías (maven | gradle | npm) · Trunk-Based Development.\n" + PR_HEAD
                + "#   quality ............ build + pruebas + cobertura + Sonar (quality-library)\n"
                + "#   security ........... CodeQL + SCA (security-library)\n" + PR_TAIL, LIB_PR_IN) \
    + validation_job('pr', 'library') + PR_LINT_JOB + LIB_QUALITY_JOB \
    + security_job('security-library', f"      stack: {E('inputs.stack')}\n") \
    + pr_gate_job(['validation', 'pr-lint', 'quality', 'security'])
open(f"{OUT}/{NAMES['lib']}-pr.yml", 'w').write(lib_pr)

lib_dev = header(f"{NAMES['lib']}-dev", """# ORQUESTADOR · library · Trunk-Based Development · push a main -> GitHub Packages (versión dev).
#   validation (vX.Y.Z-dev.N desde CHANGELOG.md, environment dev) ─ publish-dev (library-publish · npm dist-tag dev)
#   cherry-pick en paralelo del fix fusionado (label cherry-pick*) a las ramas release/* (shared-cherry-pick)
#   Sin publicación si solo cambió CI o documentación.""",
                 LIB_IN + inp('publish-dev', 'Publicar vX.Y.Z-dev.N en GitHub Packages en cada push a main.', 'boolean', False, 'true')) \
    + validation_job('dev', 'library') \
    + lib_publish_job('publish-dev', 'Publish dev', 'dev', 'validation', C('tag'), cond=f"{APP_CHANGED} && inputs.publish-dev") \
    + CHERRY_PICK_JOB
open(f"{OUT}/{NAMES['lib']}-dev.yml", 'w').write(lib_dev)

lib_rel = header(f"{NAMES['lib']}-release", """# ORQUESTADOR · library · Trunk-Based Development · release/X.Y.Z -> rc -> versión final en GitHub Packages.
#   validation (vX.Y.Z-rc.N, environments qa + prod) ─ publish-rc (environment qa · npm dist-tag rc) ─ tag rc
#   ─ [promote-to-prod] publish-prod: environment prod (aprobación) · vX.Y.Z del MISMO commit del rc (npm dist-tag latest)
#     + tag final + GitHub Release con las notas del CHANGELOG. La rama release no se fusiona de vuelta.""",
                 LIB_IN + inp('promote-to-prod', 'Publicar la versión final vX.Y.Z tras el rc (con aprobación del environment prod).', 'boolean', False, 'false')) \
    + validation_job('release', 'library') \
    + lib_publish_job('publish-rc', 'Publish rc', 'qa', 'validation', C('tag')) + f"""
  tag-rc:
    name: Tag RC
    needs: [validation, publish-rc]
    permissions:
      contents: read
      actions: read # el tag rc lo crea la App de plataforma
    uses: {wf('platform-release-rc')}
    with:
      tag: {C('tag')}
      platform-client-id: {CLIENT_ID}
{secrets_block(PLAT)}""" + lib_publish_job('publish-prod', 'Publish prod', 'prod', '[validation, tag-rc]',
                      E("format('v{0}', needs.validation.outputs.version)"), cond='inputs.promote-to-prod', rc_expr=C('tag'))
open(f"{OUT}/{NAMES['lib']}-release.yml", 'w').write(lib_rel)


for _stack in MOBILE_PLATFORMS:
    gen_mobile(_stack)
print('ok')

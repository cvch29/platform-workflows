#!/usr/bin/env python3
"""Genera los orquestadores pipeline-*.yml de platform-workflows.
Uso: python3 scripts/generate-orchestrators.py && actionlint .github/workflows/pipeline-*.yml
Editar aquí (no a mano en los YAML) para mantener las 13 variantes consistentes."""
"""Genera los orquestadores de platform-workflows v4 (pipeline-*.yml)."""
import os

A = 'main'   # platform-actions
W = 'main'   # platform-workflows
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.github', 'workflows')
E = lambda x: '${{ ' + x + ' }}'   # expresión GitHub
C = lambda k: E(f'needs.config.outputs.{k}')
MS = '["java","nodejs","golang"]'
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
# Configuración (URLs de Sonar/Nexus/ACR, clústeres, Port) y secretos los resuelve la plataforma
# (shared-config + `secrets: inherit` desde el repo del servicio). El servicio solo declara qué es.
on:
  workflow_call:
    inputs:
{inputs}
permissions:
  contents: read

jobs:
"""


def config_job(family):
    return f"""  config:
    name: Configuración
    uses: {wf('shared-config')}
    with:
      service-name: {E('inputs.service-name')}
      family: {family}
    secrets: inherit # zizmor: ignore[secrets-inherit] config central en shared-config (decisión de plataforma)
"""


def secrets_block(items):
    return '    secrets:\n' + ''.join(f'      {k}: {E("secrets." + v)}\n' for k, v in items)


AZ_NONPROD = lambda client: [('AZURE_CLIENT_ID', client), ('AZURE_TENANT_ID', 'AZURE_TENANT_ID'),
                             ('AZURE_SUBSCRIPTION_ID', 'AZURE_SUBSCRIPTION_ID_NONPROD')]
PLAT = [('PLATFORM_APP_PRIVATE_KEY', 'PLATFORM_APP_PRIVATE_KEY')]
PORT = [('PORT_CLIENT_ID', 'PORT_CLIENT_ID'), ('PORT_CLIENT_SECRET', 'PORT_CLIENT_SECRET')]
NEXUS = [('NEXUS_USERNAME', 'NEXUS_USERNAME'), ('NEXUS_PASSWORD', 'NEXUS_PASSWORD')]
SONAR = [('SONAR_TOKEN', 'SONAR_TOKEN')]


def context_job(stage, strategy_rule, changes=True):
    """stage: dev | release. Valida la rama según estrategia y clasifica cambios."""
    if stage == 'dev':
        check = """          case "$STRATEGY" in
            tbd)     EXPECTED=main ;;
            gitflow) EXPECTED=develop ;;
            *) echo "::error::branching-strategy debe ser tbd|gitflow"; exit 1 ;;
          esac
          [[ "$REF" == "$EXPECTED" ]] || { echo "::error::$STRATEGY despliega a dev solo desde $EXPECTED (rama: $REF)"; exit 1; }
          { echo "expected-version="; echo "hotfix=false"; } >> "$GITHUB_OUTPUT\""""
    else:
        check = """          case "$STRATEGY" in
            tbd)     RE='^release/[0-9]+\\.[0-9]+\\.[0-9]+$' ;;
            gitflow) RE='^(release|hotfix)/[0-9]+\\.[0-9]+\\.[0-9]+$' ;;
            *) echo "::error::branching-strategy debe ser tbd|gitflow"; exit 1 ;;
          esac
          [[ "$REF" =~ $RE ]] || { echo "::error::Rama $REF no es de estabilización válida para $STRATEGY"; exit 1; }
          HOTFIX=false; [[ "$REF" == hotfix/* ]] && HOTFIX=true
          { echo "expected-version=${REF#*/}"; echo "hotfix=$HOTFIX"; } >> "$GITHUB_OUTPUT\""""
    ch = f"""      - name: Clasificar archivos
        id: c
        uses: {act('shared/changed-files')}
        with:
          github-token: {E('github.token')}
""" if changes else ''
    app_out = E("steps.c.outputs.app || 'true'") if changes else "'true'"
    wf_out = E("steps.c.outputs.workflows || 'false'") if changes else "'false'"
    return f"""  context:
    name: Contexto ({stage})
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      expected-version: {E('steps.ctx.outputs.expected-version')}
      hotfix: {E('steps.ctx.outputs.hotfix')}
      app: {app_out}
      workflows: {wf_out}
    steps:
      - name: Validar rama y evento
        id: ctx
        env:
          STRATEGY: {E('inputs.branching-strategy')}
          STACK: {E('inputs.stack')}
          REF: {E('github.ref_name')}
          EVENT: {E('github.event_name')}
        run: |
          set -euo pipefail
          [[ "$EVENT" =~ ^(push|workflow_dispatch)$ ]] || {{ echo "::error::Solo push/workflow_dispatch"; exit 1; }}
          [[ "$STACK" =~ {strategy_rule} ]] || {{ echo "::error::stack no soportado por este pipeline: $STACK"; exit 1; }}
{check}
{ch}"""


def lint_jobs():
    """Linters de CI en dev (si cambió .github/). gitleaks y el resto de verificación de código corren en pipeline-pr."""
    return f"""
  workflow-lint:
    name: Linters CI
    needs: context
    if: needs.context.outputs.workflows == 'true'
    permissions:
      contents: read
    uses: {wf('quality-workflow-lint')}
"""


def version_job(mode, cond="needs.context.outputs.app == 'true'"):
    exp = f"\n      expected-version: {E('needs.context.outputs.expected-version')}" if mode == 'rc' else ''
    return f"""
  version:
    name: Versión ({mode})
    needs: context
    if: {cond}
    uses: {wf('shared-version')}
    with:
      mode: {mode}{exp}
"""


def security_code_job(needs='[config, version]'):
    return f"""
  security-code:
    name: Seguridad código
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


# ============================================================ MS helpers
REGISTRY_EXPR = E("inputs.stack == 'java' && needs.config.outputs.nexus-maven-url || (inputs.stack == 'nodejs' && needs.config.outputs.nexus-npm-url || needs.config.outputs.nexus-goproxy-url)")


def ms_build_job(version_expr, needs='[config, version]', mode='verify'):
    """verify: pruebas + Sonar (PR / nocturno) · package: solo artefacto (dev / release, ya verificado en el PR)."""
    if mode == 'package':
        return f"""
  build:
    name: Build
    needs: {needs}
    permissions:
      contents: read
      pull-requests: read
    uses: {wf('backend-ms-build')}
    with:
      stack: {E('inputs.stack')}
      mode: package
      version: {version_expr}
      registry-url: {REGISTRY_EXPR}
{secrets_block(NEXUS)}"""
    return f"""
  build:
    name: Build · test · Sonar
    needs: {needs}
    permissions:
      contents: read
      pull-requests: read
    uses: {wf('backend-ms-build')}
    with:
      stack: {E('inputs.stack')}
      mode: verify
      version: {version_expr}
      sonar-host-url: {C('sonar-host-url')}
      sonar-project-key: {C('sonar-project-key')}
      registry-url: {REGISTRY_EXPR}
{secrets_block(SONAR + NEXUS)}"""


def ms_iac_job(needs='[config, version]'):
    return f"""
  security-iac:
    name: Seguridad IaC
    needs: {needs}
    permissions:
      contents: read
      security-events: write
    uses: {wf('security-iac')}
    with:
      service-name: {C('service-name')}
      platform-app-id: {C('platform-app-id')}
      platform-charts-ref: {C('platform-charts-ref')}
{secrets_block(PLAT)}"""


def ms_image_job():
    return f"""
  image:
    name: Imagen
    needs: [config, version, build, security-iac]
    permissions:
      contents: read
      security-events: write
      id-token: write
    uses: {wf('platform-container')}
    with:
      service-name: {C('service-name')}
      image-tag: {E('needs.version.outputs.tag')}
      dist-artifact: {E('needs.build.outputs.dist-artifact')}
      dist-path: {E('needs.build.outputs.dist-path')}
      publish: true
      registry: {C('registry')}
      port-enabled: {E("needs.config.outputs.port-enabled == 'true'")}
{secrets_block(AZ_NONPROD('AZURE_CLIENT_ID_CI') + PORT)}"""


def ms_deploy_job(jid, name, env, needs, tag_expr, client, cond=None):
    c = f'\n    if: {cond}' if cond else ''
    sec = (AZ_NONPROD(client) if client else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]) + PLAT + PORT
    return f"""
  {jid}:
    name: {name}
    needs: {needs}{c}
    permissions:
      contents: read
      id-token: write
    uses: {wf('platform-deploy')}
    with:
      environment: {env}
      service-name: {C('service-name')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      image-tag: {tag_expr}
      test-suite: {E('inputs.test-suite')}
      aks-resource-group: {C('aks-resource-group-' + env)}
      aks-cluster-name: {C('aks-cluster-name-' + env)}
      platform-app-id: {C('platform-app-id')}
      testing-ref: {C('testing-ref')}
      port-enabled: {E("needs.config.outputs.port-enabled == 'true'")}
{secrets_block(sec)}"""


def api_publish_job(jid, env, needs, url_expr, tag_expr, client):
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
    fn = (f"\n      function-app: func-{C('service-name')}-{env}\n      function-resource-group: {C('func-resource-group-' + env)}"
          if function_app else '')
    extra = f"\n      target-mode: url\n      base-url: {base_url}{fn}" if mode == 'url' else f"""
      aks-resource-group: {C('aks-resource-group-' + env)}
      aks-cluster-name: {C('aks-cluster-name-' + env)}"""
    sec = (AZ_NONPROD(client) if (mode == 'port-forward' or function_app) else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]) + PLAT
    return f"""
  {jid}:
    name: {name}
    needs: {needs}
    permissions:
      contents: read
      id-token: write
    uses: {wf('testing-regression')}
    with:
      environment: {env}
      service-name: {C('service-name')}
      namespace: {'functions' if mode == 'url' else E('inputs.namespace')}
      service-port: {8080 if mode == 'url' else E('inputs.service-port')}
      test-suite: {E('inputs.test-suite')}
      platform-app-id: {C('platform-app-id')}
      testing-ref: {C('testing-ref')}{extra}
{secrets_block(sec)}"""


def perf_job(needs, target_url=''):
    t = f'\n      target-url: {target_url}' if target_url else ''
    return f"""
  performance-qa:
    name: Rendimiento k6 qa
    needs: {needs}
    if: needs.context.outputs.hotfix != 'true' || inputs.run-performance-on-hotfix
    permissions:
      contents: read
      id-token: write
    uses: {wf('testing-performance')}
    with:
      service-name: {C('service-name')}
      namespace: {'functions' if target_url else E('inputs.namespace')}
      service-port: {8080 if target_url else E('inputs.service-port')}
      script: {E('inputs.k6-script')}
      profile: {E('inputs.k6-profile')}{t}
      aks-resource-group: {C('aks-resource-group-qa')}
      aks-cluster-name: {C('aks-cluster-name-qa')}
      platform-app-id: {C('platform-app-id')}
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


def gates_job(needs, results, tag='needs.version.outputs.tag', anchor='deploy-qa'):
    env_lines = ''.join(f'          {k.upper().replace("-", "_")}: {E(f"needs.{k}.result")}\n' for k in results)
    keys = ' '.join(f'"{k}=${k.upper().replace("-", "_")}"' for k in results)
    props = ', '.join(f'"{k.replace("-qa", "")}": "{E(f"needs.{k}.result")}"' for k in results)
    return f"""
  gates:
    name: Gates qa
    if: always() && needs.{anchor}.result == 'success'
    needs: {needs}
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      passed: {E('steps.eval.outputs.passed')}
    steps:
      - name: Evaluar gates (skipped solo permitido en pruebas opcionales de hotfix)
        id: eval
        env:
{env_lines}        run: |
          set -euo pipefail
          PASSED=true
          for kv in {keys}; do
            k="${{kv%%=*}}"; v="${{kv#*=}}"
            echo "| $k | $v |" >> "$GITHUB_STEP_SUMMARY"
            [[ "$v" == "success" || ( "$v" == "skipped" && "$k" =~ ^(performance-qa|chaos-qa)$ ) ]] || PASSED=false
          done
          echo "passed=$PASSED" >> "$GITHUB_OUTPUT"
          [[ "$PASSED" == "true" ]] || {{ echo "::error::Gates de qa no aprobados: el rc no puede liberarse"; exit 1; }}
      - name: Port · gates del rc
        if: always() && needs.config.outputs.port-enabled == 'true'
        uses: {act('platform-engineering/port-report')}
        with:
          client-id: {E('secrets.PORT_CLIENT_ID')}
          client-secret: {E('secrets.PORT_CLIENT_SECRET')}
          blueprint: release
          identifier: {C('service-name')}-{E(tag)}
          title: {C('service-name')} {E(tag)}
          properties: '{{{props}}}'
          relations: '{{"service": "{C('service-name')}"}}'
"""


def tag_rc_job(needs, assets_artifact='', kind='image'):
    a = f"\n      artifact-kind: {kind}\n      assets-artifact: {assets_artifact}" if kind == 'assets' else f"\n      registry: {C('registry')}"
    return f"""
  tag-rc:
    name: Tag rc
    needs: {needs}
    permissions:
      contents: write
      actions: read
    uses: {wf('platform-release')}
    with:
      mode: rc
      tag: {E('needs.version.outputs.tag')}
      service-name: {C('service-name')}{a}
"""


def prod_nested_job(family, extra_with):
    return f"""
  prod:
    name: Producción
    needs: [version, gates]
    if: inputs.promote-to-prod && needs.gates.outputs.passed == 'true'
    permissions:
      contents: write
      pull-requests: write
      actions: read
      id-token: write
    uses: {wf('pipeline-' + family + '-prod')}
    with:
      rc-tag: {E('needs.version.outputs.tag')}
      service-name: {E('inputs.service-name')}
{extra_with}      # gates verificados en este mismo run; TBD no integra release/* a main
      gates-workflow: ""
      require-merged-to: ""
    secrets: inherit # zizmor: ignore[secrets-inherit] config central en shared-config (decisión de plataforma)
"""


COMMON_SVC_IN = (inp('branching-strategy', 'Estrategia de ramas del repositorio (tbd | gitflow).')
                 + inp('service-name', 'Nombre del servicio (vacío = nombre del repositorio).', req=False, default=''))
MS_IN = (inp('stack', 'Stack del microservicio (java | nodejs | golang).') + COMMON_SVC_IN
         + inp('namespace', 'Namespace del servicio en AKS.')
         + inp('service-port', 'Puerto del Service (1-65535).', 'number', False, '8080')
         + inp('test-suite', 'Carpeta de features Karate (vacío = service-name).', req=False, default='')
         + inp('openapi-path', 'Contrato OpenAPI a publicar en APIM (vacío = no se publica).', req=False, default='')
         + inp('api-path', 'Sufijo público en APIM (ej. orders).', req=False, default=''))

# ============================================================ PR (todos los stacks)
pr_inputs = (inp('stack', 'java | nodejs | golang | python | android | ios | react-native.')
             + inp('branching-strategy', 'Estrategia de ramas (tbd | gitflow).')
             + inp('service-name', 'Nombre del servicio (vacío = nombre del repositorio).', req=False, default='')
             + inp('openapi-path', 'Contrato OpenAPI (vacío = sin gobierno de API).', req=False, default='')
             + inp('ios-scheme', 'Scheme de Xcode con pruebas (ios).', req=False, default='App')
             + inp('ticket-pattern', 'Regex del ticket exigido en título o rama (vacío = no exigir).', req=False, default='[A-Z][A-Z0-9]+-[0-9]+')
             + inp('max-changed-lines', 'Máximo de líneas cambiadas por PR.', 'number', False, '800')
             + inp('require-signed-commits', 'Exigir commits firmados.', 'boolean', False, 'true'))
pr = header('pipeline-pr', """# ORQUESTADOR · Verificación de código para TODOS los stacks (backend-ms, backend-fun, mobile).
# ÚNICO lugar donde corren pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks (dev/release solo empaquetan).
#   pull_request ....... sobre el PR (governance + análisis según lo que cambió)
#   schedule ........... nocturno sobre la rama por defecto: análisis completo, baseline de Sonar/CodeQL,
#                        CVEs nuevos en dependencias e historial completo de secretos
#   workflow_dispatch .. manual sobre cualquier rama: análisis completo
#   siempre ............ secretos (gitleaks) · solo en PR: governance (título, ramas, commits)
#   .github / CI ....... linters de workflows (yamllint, actionlint, zizmor, pinning)
#   código ............. build/test/Sonar del stack + CodeQL + SCA (+ mobsfscan móvil)
#                        + IaC/Kyverno e imagen (backend-ms) + contrato OpenAPI (si aplica)
#   solo docs .......... nada más
# "PR gate" consolida el resultado: único check requerido en branch protection.""", pr_inputs) + config_job('pr') + f"""
  changes:
    name: Detectar cambios
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: read
      pull-requests: read
    outputs:
      app: {E('steps.c.outputs.app')}
      workflows: {E('steps.c.outputs.workflows')}
      label: {E('steps.ev.outputs.label')}
    steps:
      - name: Validar inputs y evento
        id: ev
        env:
          STACK: {E('inputs.stack')}
          STRATEGY: {E('inputs.branching-strategy')}
          EVENT: {E('github.event_name')}
          PR: {E('github.event.pull_request.number')}
          RUN: {E('github.run_number')}
        run: |
          set -euo pipefail
          [[ "$STACK" =~ ^(java|nodejs|golang|python|android|ios|react-native)$ ]] || {{ echo "::error::stack inválido"; exit 1; }}
          [[ "$STRATEGY" =~ ^(tbd|gitflow)$ ]] || {{ echo "::error::branching-strategy debe ser tbd|gitflow"; exit 1; }}
          # Etiqueta del build/imagen local (nunca se publica): pr-N · nightly-N · manual-N
          case "$EVENT" in
            pull_request)      LABEL="pr-$PR" ;;
            schedule)          LABEL="nightly-$RUN" ;;
            workflow_dispatch) LABEL="manual-$RUN" ;;
            *) echo "::error::Evento no soportado: $EVENT (pull_request | schedule | workflow_dispatch)"; exit 1 ;;
          esac
          [[ "$LABEL" =~ ^(pr|nightly|manual)-[0-9]+$ ]] || {{ echo "::error::No se pudo resolver la etiqueta del run"; exit 1; }}
          echo "label=$LABEL" >> "$GITHUB_OUTPUT"
      - name: Clasificar archivos
        id: c
        uses: {act('shared/changed-files')}
        with:
          github-token: {E('github.token')}
          app-pattern: '^(src/|app/|lib/|cmd/|internal/|tests?/|Sources/|Tests/|__tests__/|pom\\.xml$|build\\.gradle|settings\\.gradle|gradle/|package(-lock)?\\.json$|go\\.(mod|sum)$|requirements.*\\.txt$|function_app\\.py$|host\\.json$|project\\.yml$|app\\.json$|Dockerfile$|\\.dockerignore$|helm/|api/|openapi|\\.trivyignore$|CHANGELOG\\.md$)'

  governance:
    name: Governance
    if: github.event_name == 'pull_request'
    permissions:
      contents: read
      pull-requests: write
    uses: {wf('quality-governance')}
    with:
      branching-strategy: {E('inputs.branching-strategy')}
      ticket-pattern: {E('inputs.ticket-pattern')}
      max-changed-lines: {E('inputs.max-changed-lines')}
      require-signed-commits: {E('inputs.require-signed-commits')}

  secrets:
    name: Secretos
    permissions:
      contents: read
    uses: {wf('security-secrets')}

  workflow-lint:
    name: Linters CI
    needs: changes
    if: needs.changes.outputs.workflows == 'true'
    permissions:
      contents: read
    uses: {wf('quality-workflow-lint')}
{ms_build_job(E('needs.changes.outputs.label'), '[config, changes]').replace('''    needs: [config, changes]
''', '''    needs: [config, changes]
    if: needs.changes.outputs.app == 'true' && contains(fromJSON('%s'), inputs.stack)
''' % MS).replace('name: Build · test · Sonar', 'name: Backend-ms · build · test · Sonar')}
  fn-build:
    name: Backend-fun · build · test · Sonar
    needs: [config, changes]
    if: needs.changes.outputs.app == 'true' && inputs.stack == 'python'
    permissions:
      contents: read
      pull-requests: read
    uses: {wf('backend-fun-build')}
    with:
      mode: verify
      sonar-host-url: {C('sonar-host-url')}
      sonar-project-key: {C('sonar-project-key')}
      pip-index-url: {C('nexus-pypi-url')}
{secrets_block(SONAR)}
  mobile-build:
    name: Mobile · test · Sonar
    needs: [config, changes]
    if: needs.changes.outputs.app == 'true' && contains(fromJSON('{MOBILE}'), inputs.stack)
    permissions:
      contents: read
      pull-requests: read
    uses: {wf('mobile-test')}
    with:
      stack: {E('inputs.stack')}
      ios-scheme: {E('inputs.ios-scheme')}
      macos-runner: {C('macos-runner')}
      sonar-host-url: {C('sonar-host-url')}
      sonar-project-key: {C('sonar-project-key')}
{secrets_block(SONAR)}{security_code_job('[config, changes]').replace('''    needs: [config, changes]
''', '''    needs: [config, changes]
    if: needs.changes.outputs.app == 'true'
''')}
  security-iac:
    name: Seguridad IaC
    needs: [config, changes]
    if: needs.changes.outputs.app == 'true' && contains(fromJSON('{MS}'), inputs.stack)
    permissions:
      contents: read
      security-events: write
    uses: {wf('security-iac')}
    with:
      service-name: {C('service-name')}
      platform-app-id: {C('platform-app-id')}
      platform-charts-ref: {C('platform-charts-ref')}
{secrets_block(PLAT)}
  api-contract:
    name: Contrato OpenAPI
    needs: changes
    if: needs.changes.outputs.app == 'true' && inputs.openapi-path != ''
    permissions:
      contents: read
    uses: {wf('backend-api-contract')}
    with:
      spec-path: {E('inputs.openapi-path')}

  container:
    name: Imagen
    needs: [config, changes, build]
    if: needs.changes.outputs.app == 'true' && contains(fromJSON('{MS}'), inputs.stack)
    permissions:
      contents: read
      security-events: write
      id-token: write
    uses: {wf('platform-container')}
    with:
      service-name: {C('service-name')}
      image-tag: {E('needs.changes.outputs.label')}
      dist-artifact: {E('needs.build.outputs.dist-artifact')}
      dist-path: {E('needs.build.outputs.dist-path')}
      publish: false

  gate:
    name: PR gate
    if: always()
    needs: [config, changes, governance, secrets, workflow-lint, build, fn-build, mobile-build, security-code, security-iac, api-contract, container]
    runs-on: ubuntu-24.04
    timeout-minutes: 2
    steps:
      - name: Consolidar resultados
        env:
          NEEDS: {E('toJSON(needs)')}
        run: |
          set -euo pipefail
          echo "$NEEDS" | jq -r 'to_entries[] | "| \\(.key) | \\(.value.result) |"' >> "$GITHUB_STEP_SUMMARY"
          echo "$NEEDS" | jq -e '[.[].result] | all(. == "success" or . == "skipped")' >/dev/null \\
            || {{ echo "::error::Uno o más checks del PR fallaron o fueron cancelados"; exit 1; }}
"""
open(f'{OUT}/pipeline-pr.yml', 'w').write(pr)

# ============================================================ MS DEV
ms_dev = header('pipeline-ms-dev', """# ORQUESTADOR · backend-ms (Java | Node.js | Go en AKS) · integración + DESARROLLO.
#   TBD: push a main · GitFlow: push a develop.
#   version (vX.Y.Z-dev.N) ─ build (artefacto) ─ IaC ─ imagen runtime (Trivy + SBOM + firma) ─ deploy dev (+smoke) ─ APIM dev ─ regresión dev
#   Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks corren en pipeline-pr (PR al día con la rama base + nocturno),
#   no aquí: este pipeline solo empaqueta lo ya verificado.""",
                MS_IN) + config_job('ms') + context_job('dev', '^(java|nodejs|golang)$') + lint_jobs() + version_job('dev') \
    + ms_build_job(E('needs.version.outputs.tag'), mode='package') + ms_iac_job() + ms_image_job() \
    + ms_deploy_job('deploy-dev', 'Deploy dev', 'dev', '[config, version, image]', E('needs.version.outputs.tag'), 'AZURE_CLIENT_ID_DEV') \
    + api_publish_job('api-dev', 'dev', '[config, version, deploy-dev]', f"http://{C('service-name')}.{E('inputs.namespace')}.svc.cluster.local:{E('inputs.service-port')}", E('needs.version.outputs.tag'), 'AZURE_CLIENT_ID_DEV') \
    + regression_job('regression-dev', 'Regresión dev', 'dev', '[config, deploy-dev]', 'AZURE_CLIENT_ID_DEV')
open(f'{OUT}/pipeline-ms-dev.yml', 'w').write(ms_dev)

# ============================================================ MS RELEASE
REL_EXTRA = (inp('k6-script', 'Script k6 en platform-testing-automation.')
             + inp('k6-profile', 'Perfil de carga (smoke | load | stress | spike).', req=False, default='load')
             + inp('run-performance-on-hotfix', 'Ejecutar pruebas de carga/caos también en hotfix/*.', 'boolean', False, 'false')
             + inp('promote-to-prod', 'TBD: liberar y desplegar a prod en este mismo run tras los gates (con aprobación).', 'boolean', False, 'false'))
ms_rel_in = MS_IN + REL_EXTRA + inp('qa-base-url', 'URL https del servicio en qa (DAST).') \
    + inp('chaos-probe-path', 'Endpoint de negocio a mantener durante el caos.', req=False, default='/actuator/health/readiness') \
    + inp('chaos-experiments', 'Lista JSON de plantillas Litmus.', req=False, default='["experiments/web-api/pod-delete.yaml","experiments/web-api/pod-cpu-hog.yaml","experiments/web-api/pod-network-latency.yaml"]')
ms_rel = header('pipeline-ms-release', """# ORQUESTADOR · backend-ms · rama de estabilización -> QA (y prod en TBD).
#   TBD: release/X.Y.Z (promote-to-prod) · GitFlow: release/X.Y.Z | hotfix/X.Y.Z
#   version rc ─ build (artefacto) ─ IaC ─ imagen (Trivy + SBOM + firma) ─ tag rc ─ deploy qa (+smoke) ─ APIM qa
#     ─ regresión ─ k6 ─ chaos (Litmus) ─┐
#     ─ DAST ────────────────────────────┴─ gates (Port) ─ [TBD] pipeline-ms-prod
#   Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks: en pipeline-pr (los fixes llegan a release/* por PR).""", ms_rel_in) \
    + config_job('ms') + context_job('release', '^(java|nodejs|golang)$', changes=False) + lint_jobs() \
    + version_job('rc', "always() && needs.context.result == 'success'").replace("    needs: context\n    if: always() && needs.context.result == 'success'\n", "    needs: context\n") \
    + ms_build_job(E('needs.version.outputs.tag'), mode='package') + ms_iac_job() + ms_image_job() \
    + tag_rc_job('[config, version, image]') \
    + ms_deploy_job('deploy-qa', 'Deploy qa', 'qa', '[config, version, tag-rc]', E('needs.version.outputs.tag'), 'AZURE_CLIENT_ID_QA') \
    + api_publish_job('api-qa', 'qa', '[config, version, deploy-qa]', f"http://{C('service-name')}.{E('inputs.namespace')}.svc.cluster.local:{E('inputs.service-port')}", E('needs.version.outputs.tag'), 'AZURE_CLIENT_ID_QA') \
    + regression_job('regression-qa', 'Regresión qa', 'qa', '[config, deploy-qa]', 'AZURE_CLIENT_ID_QA') \
    + perf_job('[config, context, regression-qa]') + f"""
  chaos-qa:
    name: Chaos qa
    needs: [config, performance-qa] # en serie: no mezclar carga y caos; en hotfix se omite junto con k6
    permissions:
      contents: read
      id-token: write
    uses: {wf('chaos-litmus')}
    with:
      experiments: {E('inputs.chaos-experiments')}
      service-name: {C('service-name')}
      service-port: {E('inputs.service-port')}
      probe-path: {E('inputs.chaos-probe-path')}
      target-namespace: {E('inputs.namespace')}
      aks-resource-group: {C('aks-resource-group-qa')}
      aks-cluster-name: {C('aks-cluster-name-qa')}
      platform-app-id: {C('platform-app-id')}
      chaos-ref: {C('chaos-ref')}
{secrets_block(AZ_NONPROD('AZURE_CLIENT_ID_QA') + PLAT)}""" \
    + dast_job('deploy-qa', E('inputs.qa-base-url')) \
    + gates_job('[config, version, deploy-qa, regression-qa, performance-qa, chaos-qa, dast-qa]', ['regression-qa', 'performance-qa', 'chaos-qa', 'dast-qa']) \
    + prod_nested_job('ms', f"""      stack: {E('inputs.stack')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      test-suite: {E('inputs.test-suite')}
      openapi-path: {E('inputs.openapi-path')}
      api-path: {E('inputs.api-path')}
""")
open(f'{OUT}/pipeline-ms-release.yml', 'w').write(ms_rel)

# ============================================================ PROD helpers (ms / fn / mobile)
PROD_COMMON_IN = (inp('rc-tag', 'rc a liberar (vX.Y.Z-rc.N). Vacío = el tag desde el que se ejecutó el workflow.', req=False, default='')
                  + inp('service-name', 'Nombre del servicio (vacío = nombre del repositorio).', req=False, default='')
                  + inp('require-merged-to', 'Rama que debe contener el rc (GitFlow: main). Vacío = no validar.', req=False, default='')
                  + inp('gates-workflow', 'Workflow cuyos gates deben estar en verde para el rc (GitFlow: release.yml).', req=False, default='')
                  + inp('backmerge-to', 'Rama destino del back-merge tras liberar (GitFlow: develop).', req=False, default=''))


def readiness_job():
    return f"""
  readiness:
    name: Release readiness
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: read
      actions: read
    outputs:
      rc-tag: {E('steps.rc.outputs.tag')}
      final-tag: {E('steps.check.outputs.final-tag')}
      version: {E('steps.check.outputs.version')}
    steps:
      - name: Resolver rc (input o tag de ejecución)
        id: rc
        env:
          INPUT_RC: {E('inputs.rc-tag')}
          REF_TYPE: {E('github.ref_type')}
          REF: {E('github.ref_name')}
        run: |
          set -euo pipefail
          RC="$INPUT_RC"
          [[ -n "$RC" || "$REF_TYPE" != "tag" ]] || RC="$REF"
          [[ -n "$RC" ]] || {{ echo "::error::Indica rc-tag o ejecuta el workflow desde el tag del rc"; exit 1; }}
          echo "tag=$RC" >> "$GITHUB_OUTPUT"
      - name: Checkout
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - name: Validar rc
        id: check
        uses: {act('platform-engineering/release-readiness')}
        with:
          rc-tag: {E('steps.rc.outputs.tag')}
          github-token: {E('github.token')}
          require-merged-to: {E('inputs.require-merged-to')}
          gates-workflow: {E('inputs.gates-workflow')}
"""


def release_final_job(kind):
    reg = f"\n      registry: {C('registry')}" if kind == 'image' else ''
    sec = AZ_NONPROD('AZURE_CLIENT_ID_CI') + PORT if kind == 'image' else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')] + PORT
    return f"""
  release:
    name: Release final
    needs: [config, readiness]
    permissions:
      contents: write
      id-token: write
    uses: {wf('platform-release')}
    with:
      mode: final
      tag: {E('needs.readiness.outputs.final-tag')}
      source-rc-tag: {E('needs.readiness.outputs.rc-tag')}
      service-name: {C('service-name')}
      artifact-kind: {kind}{reg}
      port-enabled: {E("needs.config.outputs.port-enabled == 'true'")}
{secrets_block(sec)}"""


def backmerge_job(needs):
    return f"""
  backmerge:
    name: Back-merge
    needs: {needs}
    if: inputs.backmerge-to != ''
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: read
    steps:
      - name: Token del repo (el PR debe disparar los checks; GITHUB_TOKEN no lo hace)
        id: token
        uses: actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc # v3.4.0
        with:
          app-id: {C('platform-app-id')}
          private-key: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
          owner: {E('github.repository_owner')}
          repositories: {E('github.event.repository.name')}
          permission-contents: read
          permission-pull-requests: write
      - name: PR main -> {E('inputs.backmerge-to')}
        uses: {act('shared/gitflow-backmerge')}
        with:
          github-token: {E('steps.token.outputs.token')}
          release-tag: {E('needs.readiness.outputs.final-tag')}
          target-branch: {E('inputs.backmerge-to')}
"""


PROD_HEADER = """#   GitFlow : prod.yml manual (workflow_dispatch) desde el tag del rc o indicando rc-tag; exige rc integrado
#             en main (PR release/* -> main completado) y release.yml en verde para ese commit.
#   TBD     : lo invoca el orquestador de release en el mismo run tras los gates."""

# ============================================================ MS PROD
ms_prod_in = inp('stack', 'java | nodejs | golang.') + PROD_COMMON_IN + inp('namespace', 'Namespace del servicio en AKS.') \
    + inp('service-port', 'Puerto del Service.', 'number', False, '8080') + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default='') \
    + inp('openapi-path', 'Contrato OpenAPI (vacío = sin APIM).', req=False, default='') + inp('api-path', 'Sufijo público en APIM.', req=False, default='')
ms_prod = header('pipeline-ms-prod', "# ORQUESTADOR · backend-ms · PRODUCCIÓN de un rc validado.\n" + PROD_HEADER
                 + "\n#   readiness ─ release final (MISMA imagen, mismo digest) ─ deploy prod (aprobación + canary + smoke) ─ APIM prod ─ back-merge",
                 ms_prod_in) + config_job('ms') + readiness_job() + release_final_job('image') \
    + ms_deploy_job('deploy-prod', 'Deploy prod', 'prod', '[config, readiness, release]', E('needs.readiness.outputs.final-tag'), None) \
    + api_publish_job('api-prod', 'prod', '[config, readiness, deploy-prod]', f"http://{C('service-name')}.{E('inputs.namespace')}.svc.cluster.local:{E('inputs.service-port')}", E('needs.readiness.outputs.final-tag'), None) \
    + backmerge_job('[config, readiness, deploy-prod]')
open(f'{OUT}/pipeline-ms-prod.yml', 'w').write(ms_prod)

# ============================================================ MS ROLLBACK
ms_rb_in = (inp('environment', 'Ambiente a revertir (dev | qa | prod).') + inp('target-version', 'Tag destino (vacío = versión anterior menor desplegada).', req=False, default='')
            + inp('reason', 'Motivo del rollback (incidente / ticket).') + inp('service-name', 'Nombre del servicio (vacío = repositorio).', req=False, default='')
            + inp('namespace', 'Namespace en AKS.') + inp('service-port', 'Puerto del Service.', 'number', False, '8080')
            + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default=''))
ms_rb = header('pipeline-ms-rollback', """# ORQUESTADOR · backend-ms · ROLLBACK GitOps.
#   Solo a versiones ya desplegadas en el ambiente (historial de platform-charts); por defecto la anterior MENOR.
#   Argo Rollouts aplica rollbackWindow (sin repetir canary). prod exige la aprobación del environment.""", ms_rb_in) + config_job('ms') + f"""
  resolve:
    name: Resolver versión destino
    needs: config
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      target-tag: {E('steps.history.outputs.target-tag')}
      source-revision: {E('steps.history.outputs.source-revision')}
      resource-group: {E('steps.cluster.outputs.rg')}
      cluster-name: {E('steps.cluster.outputs.name')}
    steps:
      - name: Validar solicitud
        id: cluster
        env:
          ENVIRONMENT: {E('inputs.environment')}
          REASON: {E('inputs.reason')}
          ACTOR: {E('github.actor')}
          RG_DEV: {C('aks-resource-group-dev')}
          CL_DEV: {C('aks-cluster-name-dev')}
          RG_QA: {C('aks-resource-group-qa')}
          CL_QA: {C('aks-cluster-name-qa')}
          RG_PROD: {C('aks-resource-group-prod')}
          CL_PROD: {C('aks-cluster-name-prod')}
        run: |
          set -euo pipefail
          case "$ENVIRONMENT" in
            dev)  RG="$RG_DEV";  CL="$CL_DEV" ;;
            qa)   RG="$RG_QA";   CL="$CL_QA" ;;
            prod) RG="$RG_PROD"; CL="$CL_PROD" ;;
            *) echo "::error::environment debe ser dev|qa|prod"; exit 1 ;;
          esac
          (( ${{#REASON}} >= 10 )) || {{ echo "::error::reason obligatorio (mín. 10 caracteres, incluye ticket/incidente)"; exit 1; }}
          {{ echo "rg=$RG"; echo "name=$CL"; }} >> "$GITHUB_OUTPUT"
          {{ echo "### Rollback solicitado por @$ACTOR en $ENVIRONMENT"; echo "> $REASON"; }} >> "$GITHUB_STEP_SUMMARY"
      - name: Token de plataforma (lectura)
        id: token
        uses: actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc # v3.4.0
        with:
          app-id: {C('platform-app-id')}
          private-key: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
          owner: {E('github.repository_owner')}
          repositories: platform-charts
          permission-contents: read
      - name: Checkout platform-charts (historial)
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          repository: {E('github.repository_owner')}/platform-charts
          token: {E('steps.token.outputs.token')}
          path: platform-charts
          fetch-depth: 0
          persist-credentials: false
      - name: Historial GitOps
        id: history
        uses: {act('platform-engineering/gitops-history')}
        with:
          gitops-path: platform-charts
          environment: {E('inputs.environment')}
          service-name: {C('service-name')}
          target-version: {E('inputs.target-version')}

  rollback:
    name: Rollback {E('inputs.environment')}
    needs: [config, resolve]
    permissions:
      contents: read
      id-token: write
    uses: {wf('platform-deploy')}
    with:
      environment: {E('inputs.environment')}
      change-type: rollback
      service-name: {C('service-name')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      image-tag: {E('needs.resolve.outputs.target-tag')}
      source-revision: {E('needs.resolve.outputs.source-revision')}
      test-suite: {E('inputs.test-suite')}
      aks-resource-group: {E('needs.resolve.outputs.resource-group')}
      aks-cluster-name: {E('needs.resolve.outputs.cluster-name')}
      platform-app-id: {C('platform-app-id')}
      testing-ref: {C('testing-ref')}
      port-enabled: {E("needs.config.outputs.port-enabled == 'true'")}
    secrets:
      # prod: identidades del GitHub Environment "prod" (con aprobación)
      AZURE_CLIENT_ID: {E("inputs.environment == 'qa' && secrets.AZURE_CLIENT_ID_QA || (inputs.environment == 'dev' && secrets.AZURE_CLIENT_ID_DEV || '')")}
      AZURE_SUBSCRIPTION_ID: {E("inputs.environment != 'prod' && secrets.AZURE_SUBSCRIPTION_ID_NONPROD || ''")}
      AZURE_TENANT_ID: {E('secrets.AZURE_TENANT_ID')}
      PLATFORM_APP_PRIVATE_KEY: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
      PORT_CLIENT_ID: {E('secrets.PORT_CLIENT_ID')}
      PORT_CLIENT_SECRET: {E('secrets.PORT_CLIENT_SECRET')}
"""
open(f'{OUT}/pipeline-ms-rollback.yml', 'w').write(ms_rb)


# ============================================================ FN (Azure Functions · Python)
def fn_deploy_job(jid, env, needs, version_expr, source, client, change='deploy', cond=None):
    c = f'\n    if: {cond}' if cond else ''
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
      resource-group: {C('func-resource-group-' + env) if env != E('inputs.environment') else E("inputs.environment == 'prod' && needs.config.outputs.func-resource-group-prod || (inputs.environment == 'qa' && needs.config.outputs.func-resource-group-qa || needs.config.outputs.func-resource-group-dev)")}
      test-suite: {E('inputs.test-suite')}
      platform-app-id: {C('platform-app-id')}
      testing-ref: {C('testing-ref')}
      port-enabled: {E("needs.config.outputs.port-enabled == 'true'")}
{secrets_block(sec)}"""


FN_IN = (inp('stack', 'Stack de la función (python).', req=False, default='python') + COMMON_SVC_IN
         + inp('python-version', 'Runtime de Python (3.11 | 3.12 | 3.13).', req=False, default='3.12')
         + inp('test-suite', 'Carpeta de features Karate (vacío = service-name).', req=False, default='')
         + inp('openapi-path', 'Contrato OpenAPI a publicar en APIM (vacío = no se publica).', req=False, default='')
         + inp('api-path', 'Sufijo público en APIM.', req=False, default=''))


def fn_build_job(version_expr):
    """Solo paquete: pruebas, Sonar y pip-audit ya corrieron en pipeline-pr."""
    return f"""
  build:
    name: Paquete
    needs: [config, version]
    permissions:
      contents: read
      pull-requests: read
    uses: {wf('backend-fun-build')}
    with:
      mode: package
      version: {version_expr}
      python-version: {E('inputs.python-version')}
      pip-index-url: {C('nexus-pypi-url')}
"""


fn_dev = header('pipeline-fn-dev', """# ORQUESTADOR · backend-fun (Azure Functions · Python) · integración + DESARROLLO.
#   version (vX.Y.Z-dev.N) ─ zip Run-From-Package ─ deploy func-<servicio>-dev (+smoke) ─ APIM dev ─ regresión dev
#   Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks: en pipeline-pr (PR al día con la rama base + nocturno), no aquí.""", FN_IN) \
    + config_job('fn') + context_job('dev', '^python$') + lint_jobs() + version_job('dev') \
    + fn_build_job(E('needs.version.outputs.tag')) \
    + fn_deploy_job('deploy-dev', 'dev', '[config, version, build]', E('needs.version.outputs.tag'), 'artifact', 'AZURE_CLIENT_ID_DEV') \
    + api_publish_job('api-dev', 'dev', '[config, version, deploy-dev]', E('needs.deploy-dev.outputs.url'), E('needs.version.outputs.tag'), 'AZURE_CLIENT_ID_DEV') \
    + regression_job('regression-dev', 'Regresión dev', 'dev', '[config, deploy-dev]', 'AZURE_CLIENT_ID_DEV', 'url', E('needs.deploy-dev.outputs.url'), function_app=True)
open(f'{OUT}/pipeline-fn-dev.yml', 'w').write(fn_dev)

fn_rel_in = FN_IN + REL_EXTRA
fn_rel = header('pipeline-fn-release', """# ORQUESTADOR · backend-fun · rama de estabilización -> QA (y prod en TBD).
#   version rc ─ paquete ─ tag rc (pre-release con el zip) ─ deploy qa (+smoke) ─ APIM qa
#   ─ regresión ─ k6 (k6-operator en AKS qa contra la Function) ─ DAST ─ gates ─ [TBD] pipeline-fn-prod
#   (Chaos Litmus no aplica a PaaS; resiliencia de Functions: Azure Chaos Studio, fuera de este pipeline)
#   Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks: en pipeline-pr (PR al día con la rama base + nocturno), no aquí.""", fn_rel_in) \
    + config_job('fn') + context_job('release', '^python$', changes=False) + lint_jobs() \
    + version_job('rc', 'x').replace("    needs: context\n    if: x\n", "    needs: context\n") \
    + fn_build_job(E('needs.version.outputs.tag')) \
    + tag_rc_job('[config, version, build]', 'function-package', 'assets') \
    + fn_deploy_job('deploy-qa', 'qa', '[config, version, tag-rc]', E('needs.version.outputs.tag'), 'artifact', 'AZURE_CLIENT_ID_QA') \
    + api_publish_job('api-qa', 'qa', '[config, version, deploy-qa]', E('needs.deploy-qa.outputs.url'), E('needs.version.outputs.tag'), 'AZURE_CLIENT_ID_QA') \
    + regression_job('regression-qa', 'Regresión qa', 'qa', '[config, deploy-qa]', 'AZURE_CLIENT_ID_QA', 'url', E('needs.deploy-qa.outputs.url'), function_app=True) \
    + perf_job('[config, context, deploy-qa, regression-qa]', E('needs.deploy-qa.outputs.url')) \
    + dast_job('deploy-qa', E('needs.deploy-qa.outputs.url')) \
    + gates_job('[config, version, deploy-qa, regression-qa, performance-qa, dast-qa]', ['regression-qa', 'performance-qa', 'dast-qa']) \
    + prod_nested_job('fn', f"""      test-suite: {E('inputs.test-suite')}
      openapi-path: {E('inputs.openapi-path')}
      api-path: {E('inputs.api-path')}
""")
open(f'{OUT}/pipeline-fn-release.yml', 'w').write(fn_rel)

fn_prod_in = PROD_COMMON_IN + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default='') \
    + inp('openapi-path', 'Contrato OpenAPI (vacío = sin APIM).', req=False, default='') + inp('api-path', 'Sufijo público en APIM.', req=False, default='')
fn_prod = header('pipeline-fn-prod', "# ORQUESTADOR · backend-fun · PRODUCCIÓN de un rc validado.\n" + PROD_HEADER
                 + "\n#   readiness ─ release final (MISMO zip, sha256 verificado) ─ deploy slot staging + smoke ─ swap (aprobación) ─ APIM ─ back-merge",
                 fn_prod_in) + config_job('fn') + readiness_job() + release_final_job('assets') \
    + fn_deploy_job('deploy-prod', 'prod', '[config, readiness, release]', E('needs.readiness.outputs.final-tag'), 'release', None) \
    + api_publish_job('api-prod', 'prod', '[config, readiness, deploy-prod]', E('needs.deploy-prod.outputs.url'), E('needs.readiness.outputs.final-tag'), None) \
    + backmerge_job('[config, readiness, deploy-prod]')
open(f'{OUT}/pipeline-fn-prod.yml', 'w').write(fn_prod)

fn_rb_in = (inp('environment', 'Ambiente a revertir (dev | qa | prod).') + inp('target-version', 'Tag liberado a redesplegar (vacío en prod = swap inmediato a la versión anterior).', req=False, default='')
            + inp('reason', 'Motivo del rollback (incidente / ticket).') + inp('service-name', 'Nombre del servicio (vacío = repositorio).', req=False, default='')
            + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default=''))
fn_rb = header('pipeline-fn-rollback', """# ORQUESTADOR · backend-fun · ROLLBACK.
#   prod sin versión -> swap inverso de slots (inmediato: la versión anterior quedó en staging).
#   con versión      -> redeploy del zip del GitHub Release de ese tag (rc en dev/qa, final en prod).""", fn_rb_in) + config_job('fn') + f"""
  validate:
    name: Validar solicitud
    needs: config
    runs-on: ubuntu-24.04
    timeout-minutes: 3
    permissions:
      contents: read
    outputs:
      source: {E('steps.v.outputs.source')}
    steps:
      - name: Modo de rollback
        id: v
        env:
          ENVIRONMENT: {E('inputs.environment')}
          TARGET: {E('inputs.target-version')}
          REASON: {E('inputs.reason')}
          ACTOR: {E('github.actor')}
          GH_TOKEN: {E('github.token')}
          REPO: {E('github.repository')}
        run: |
          set -euo pipefail
          [[ "$ENVIRONMENT" =~ ^(dev|qa|prod)$ ]] || {{ echo "::error::environment inválido"; exit 1; }}
          (( ${{#REASON}} >= 10 )) || {{ echo "::error::reason obligatorio (mín. 10 caracteres)"; exit 1; }}
          if [[ -z "$TARGET" ]]; then
            [[ "$ENVIRONMENT" == "prod" ]] || {{ echo "::error::En $ENVIRONMENT indica target-version (no hay slots)"; exit 1; }}
            SOURCE=swap
          else
            gh release view "$TARGET" --repo "$REPO" >/dev/null || {{ echo "::error::$TARGET no tiene GitHub Release con paquete"; exit 1; }}
            SOURCE=release
          fi
          echo "source=$SOURCE" >> "$GITHUB_OUTPUT"
          {{ echo "### Rollback $ENVIRONMENT por @$ACTOR ($SOURCE ${{TARGET:-swap}})"; echo "> $REASON"; }} >> "$GITHUB_STEP_SUMMARY"
""" + fn_deploy_job('rollback', E('inputs.environment'), '[config, validate]', E("inputs.target-version || 'swap'"), E('needs.validate.outputs.source'), None, 'rollback').replace(
    f"""    secrets:
      AZURE_TENANT_ID""", f"""    secrets:
      AZURE_CLIENT_ID: {E("inputs.environment == 'qa' && secrets.AZURE_CLIENT_ID_QA || (inputs.environment == 'dev' && secrets.AZURE_CLIENT_ID_DEV || '')")}
      AZURE_SUBSCRIPTION_ID: {E("inputs.environment != 'prod' && secrets.AZURE_SUBSCRIPTION_ID_NONPROD || ''")}
      AZURE_TENANT_ID""")
open(f'{OUT}/pipeline-fn-rollback.yml', 'w').write(fn_rb)

# ============================================================ MOBILE
MOB_IN = (inp('stack', 'Stack móvil (android | ios | react-native).') + COMMON_SVC_IN
          + inp('android-package', 'applicationId Android (android | react-native).', req=False, default='')
          + inp('ios-bundle-id', 'Bundle identifier iOS (ios | react-native).', req=False, default='')
          + inp('apple-team-id', 'Apple Team ID (ios | react-native).', req=False, default='')
          + inp('ios-scheme', 'Scheme de Xcode.', req=False, default='App')
          + inp('firebase-app-id-android', 'Firebase App ID Android.', req=False, default='')
          + inp('firebase-app-id-ios', 'Firebase App ID iOS.', req=False, default=''))
HAS_ANDROID = "contains(fromJSON('[\"android\",\"react-native\"]'), inputs.stack)"
HAS_IOS = "contains(fromJSON('[\"ios\",\"react-native\"]'), inputs.stack)"
SIGN_SECRETS = ['ANDROID_KEYSTORE_BASE64', 'ANDROID_KEYSTORE_PASSWORD', 'ANDROID_KEY_ALIAS', 'ANDROID_KEY_PASSWORD',
                'IOS_DIST_CERT_P12_BASE64', 'IOS_DIST_CERT_PASSWORD', 'IOS_APPSTORE_PROFILE_BASE64', 'IOS_ADHOC_PROFILE_BASE64']
STORE_SECRETS = ['PLAY_SERVICE_ACCOUNT_JSON', 'APPSTORE_API_KEY_ID', 'APPSTORE_API_ISSUER_ID', 'APPSTORE_API_KEY_P8_BASE64']


def mobile_package_job(platform):
    cond = HAS_ANDROID if platform == 'android' else HAS_IOS
    bid = E('inputs.android-package') if platform == 'android' else E('inputs.ios-bundle-id')
    return f"""
  package-{platform}:
    name: Build firmado {platform}
    needs: [config, version]
    if: {cond}
    permissions:
      contents: read
    uses: {wf('mobile-package')}
    with:
      platform: {platform}
      framework: {E("inputs.stack == 'react-native' && 'react-native' || 'native'")}
      version-name: {E('needs.version.outputs.version')}
      build-number: {E('needs.version.outputs.build-number')}
      bundle-id: {bid}
      apple-team-id: {E('inputs.apple-team-id')}
      ios-scheme: {E('inputs.ios-scheme')}
      macos-runner: {C('macos-runner')}
{secrets_block([(s, s) for s in SIGN_SECRETS])}"""


def mobile_distribute_job(platform, stage, needs, build_expr="needs.version.outputs.build-number", version_expr='needs.version.outputs.version', binaries=True, firebase=True):
    cond = HAS_ANDROID if platform == 'android' else HAS_IOS
    bid = E('inputs.android-package') if platform == 'android' else E('inputs.ios-bundle-id')
    fb = E('inputs.firebase-app-id-android') if platform == 'android' else E('inputs.firebase-app-id-ios')
    b = f"\n      binaries-artifact: mobile-{platform}" if binaries else ''
    fbl = f"\n      firebase-app-id: {fb}\n      gcp-wif-provider: {C('gcp-wif-provider')}\n      gcp-service-account: {C('gcp-service-account')}" if firebase else ''
    return f"""
  {stage}-{platform}:
    name: Distribución {stage} {platform}
    needs: {needs}
    if: {cond}
    permissions:
      contents: read
      id-token: write
      actions: read
    uses: {wf('mobile-distribute')}
    with:
      stage: {stage}
      platform: {platform}
      service-name: {C('service-name')}
      bundle-id: {bid}
      version-name: {E(version_expr)}
      build-number: {E(build_expr)}{b}{fbl}
      port-enabled: {E("needs.config.outputs.port-enabled == 'true'")}
{secrets_block([(s, s) for s in STORE_SECRETS] + PORT)}"""


mob_dev = header('pipeline-mobile-dev', """# ORQUESTADOR · mobile (Android nativo | iOS nativo | React Native) · integración + DESARROLLO.
#   version (X.Y.Z + build number) ─ builds firmados ─ Firebase App Distribution (grupo dev-team)
#   Pruebas, cobertura, SonarQube, CodeQL/SCA, mobsfscan y gitleaks: en pipeline-pr (PR al día con la rama base + nocturno), no aquí.""", MOB_IN) \
    + config_job('mobile') + context_job('dev', '^(android|ios|react-native)$') + lint_jobs() + version_job('dev') \
    + mobile_package_job('android') + mobile_package_job('ios') \
    + mobile_distribute_job('android', 'dev', '[config, version, package-android]') \
    + mobile_distribute_job('ios', 'dev', '[config, version, package-ios]')
open(f'{OUT}/pipeline-mobile-dev.yml', 'w').write(mob_dev)

mob_rel_in = MOB_IN + inp('kobiton-suite', 'Suite E2E en platform-testing-automation/mobile.') \
    + inp('run-performance-on-hotfix', 'No aplica a móvil (compatibilidad de interfaz).', 'boolean', False, 'false') \
    + inp('promote-to-prod', 'TBD: promover a stores en este mismo run tras los gates (con aprobación).', 'boolean', False, 'false') \
    + inp('play-rollout', 'Fracción inicial del rollout en Google Play (0.01-1.0).', req=False, default='0.1')


def kobiton_job(platform):
    cond = HAS_ANDROID if platform == 'android' else HAS_IOS
    return f"""
  e2e-{platform}:
    name: E2E Kobiton {platform}
    needs: [config, package-{platform}]
    if: {cond}
    permissions:
      contents: read
      actions: read
    uses: {wf('testing-mobile')}
    with:
      platform: {platform}
      binaries-artifact: mobile-{platform}
      suite: {E('inputs.kobiton-suite')}
      platform-app-id: {C('platform-app-id')}
      testing-ref: {C('testing-ref')}
{secrets_block([('KOBITON_USERNAME', 'KOBITON_USERNAME'), ('KOBITON_API_KEY', 'KOBITON_API_KEY')] + PLAT)}"""


mob_gate_results = ['qa-android', 'qa-ios', 'e2e-android', 'e2e-ios']
mob_rel = header('pipeline-mobile-release', """# ORQUESTADOR · mobile · rama de estabilización -> QA (y stores en TBD).
#   version rc ─ builds firmados (AAB/APK · IPA app-store/ad hoc) ─ tag rc (pre-release con binarios)
#   ─ Play internal + TestFlight + Firebase qa-team ─ E2E Kobiton en dispositivos reales ─ gates ─ [TBD] pipeline-mobile-prod
#   Pruebas, cobertura, SonarQube, CodeQL/SCA, mobsfscan y gitleaks: en pipeline-pr (los fixes llegan a release/* por PR).""", mob_rel_in) \
    + config_job('mobile') + context_job('release', '^(android|ios|react-native)$', changes=False) + lint_jobs() \
    + version_job('rc', 'x').replace("    needs: context\n    if: x\n", "    needs: context\n") \
    + mobile_package_job('android') + mobile_package_job('ios') + f"""
  tag-rc:
    name: Tag rc
    needs: [config, version, package-android, package-ios]
    if: always() && needs.version.result == 'success' && !contains(needs.*.result, 'failure') && !contains(needs.*.result, 'cancelled')
    permissions:
      contents: write
      actions: read
    uses: {wf('platform-release')}
    with:
      mode: rc
      tag: {E('needs.version.outputs.tag')}
      service-name: {C('service-name')}
      artifact-kind: assets
      assets-artifact: mobile-*
""" + mobile_distribute_job('android', 'qa', '[config, version, tag-rc]') \
    + mobile_distribute_job('ios', 'qa', '[config, version, tag-rc]') \
    + kobiton_job('android') + kobiton_job('ios') + f"""
  gates:
    name: Gates qa
    if: always() && needs.tag-rc.result == 'success'
    needs: [config, version, tag-rc, qa-android, qa-ios, e2e-android, e2e-ios]
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      passed: {E('steps.eval.outputs.passed')}
    steps:
      - name: Evaluar gates (skipped = plataforma que el stack no tiene)
        id: eval
        env:
          NEEDS: {E('toJSON(needs)')}
        run: |
          set -euo pipefail
          echo "$NEEDS" | jq -r 'to_entries[] | "| \\(.key) | \\(.value.result) |"' >> "$GITHUB_STEP_SUMMARY"
          if echo "$NEEDS" | jq -e '[.[].result] | all(. == "success" or . == "skipped")' >/dev/null; then P=true; else P=false; fi
          echo "passed=$P" >> "$GITHUB_OUTPUT"
          [[ "$P" == "true" ]] || {{ echo "::error::Gates de qa no aprobados"; exit 1; }}
      - name: Port · gates del rc
        if: always() && needs.config.outputs.port-enabled == 'true'
        uses: {act('platform-engineering/port-report')}
        with:
          client-id: {E('secrets.PORT_CLIENT_ID')}
          client-secret: {E('secrets.PORT_CLIENT_SECRET')}
          blueprint: release
          identifier: {C('service-name')}-{E('needs.version.outputs.tag')}
          title: {C('service-name')} {E('needs.version.outputs.tag')}
          properties: >-
            {{"regression": "{E("(needs.e2e-android.result == 'failure' || needs.e2e-ios.result == 'failure') && 'failure' || 'success'")}", "status": "built"}}
          relations: '{{"service": "{C('service-name')}"}}'
""" + prod_nested_job('mobile', f"""      stack: {E('inputs.stack')}
      android-package: {E('inputs.android-package')}
      ios-bundle-id: {E('inputs.ios-bundle-id')}
      play-rollout: {E('inputs.play-rollout')}
""")
open(f'{OUT}/pipeline-mobile-release.yml', 'w').write(mob_rel)

mob_prod_in = inp('stack', 'android | ios | react-native.') + PROD_COMMON_IN \
    + inp('android-package', 'applicationId Android.', req=False, default='') + inp('ios-bundle-id', 'Bundle identifier iOS.', req=False, default='') \
    + inp('play-rollout', 'Fracción inicial del rollout en Google Play (0.01-1.0).', req=False, default='0.1')
mob_prod = header('pipeline-mobile-prod', "# ORQUESTADOR · mobile · PRODUCCIÓN (stores) de un rc validado: se promueve el MISMO build, no se recompila.\n" + PROD_HEADER
                  + "\n#   readiness ─ release final (assets del rc) ─ Play: internal -> production (rollout escalonado) · App Store: revisión + phased release ─ back-merge",
                  mob_prod_in) + config_job('mobile') + readiness_job() + release_final_job('assets') + f"""
  build-info:
    name: Build numbers del rc
    needs: readiness
    runs-on: ubuntu-24.04
    timeout-minutes: 3
    permissions:
      contents: read
    outputs:
      android: {E('steps.bi.outputs.android')}
      ios: {E('steps.bi.outputs.ios')}
    steps:
      - name: Leer build-info del pre-release
        id: bi
        env:
          GH_TOKEN: {E('github.token')}
          RC: {E('needs.readiness.outputs.rc-tag')}
          REPO: {E('github.repository')}
        run: |
          set -euo pipefail
          gh release download "$RC" --repo "$REPO" --pattern 'build-info-*.json' --dir bi
          for p in android ios; do
            [[ -f "bi/build-info-$p.json" ]] && echo "$p=$(jq -r .buildNumber "bi/build-info-$p.json")" >> "$GITHUB_OUTPUT" || echo "$p=" >> "$GITHUB_OUTPUT"
          done
""" + mobile_distribute_job('android', 'prod', '[config, readiness, release, build-info]', 'needs.build-info.outputs.android', 'needs.readiness.outputs.version', False, False).replace(
    "      port-enabled", f"      play-rollout: {E('inputs.play-rollout')}\n      port-enabled") \
    + mobile_distribute_job('ios', 'prod', '[config, readiness, release, build-info]', 'needs.build-info.outputs.ios', 'needs.readiness.outputs.version', False, False) \
    + backmerge_job('[config, readiness, prod-android, prod-ios]').replace("    if: inputs.backmerge-to != ''", "    if: always() && inputs.backmerge-to != '' && !contains(needs.*.result, 'failure')")
open(f'{OUT}/pipeline-mobile-prod.yml', 'w').write(mob_prod)

mob_rb_in = (inp('platform', 'Plataforma (android | ios).') + inp('version', 'Versión en producción a detener (X.Y.Z).')
             + inp('reason', 'Motivo (incidente / ticket).') + inp('service-name', 'Nombre de la app (vacío = repositorio).', req=False, default='')
             + inp('android-package', 'applicationId Android.', req=False, default='') + inp('ios-bundle-id', 'Bundle identifier iOS.', req=False, default=''))
mob_rb = header('pipeline-mobile-rollback', """# ORQUESTADOR · mobile · "ROLLBACK" en stores.
#   Las apps instaladas no se pueden revertir: se DETIENE la exposición de la versión defectuosa
#   (Play: halt del rollout escalonado · App Store: pausa del phased release) y se corrige con un hotfix (nuevo build).
#   Mitigación inmediata recomendada: feature flags / remote config para apagar la funcionalidad afectada.""", mob_rb_in) + config_job('mobile') + f"""
  resolve:
    name: Resolver build en producción
    needs: config
    runs-on: ubuntu-24.04
    timeout-minutes: 3
    permissions:
      contents: read
    outputs:
      build-number: {E('steps.r.outputs.build')}
    steps:
      - name: build-info del release
        id: r
        env:
          GH_TOKEN: {E('github.token')}
          VERSION: {E('inputs.version')}
          PLATFORM: {E('inputs.platform')}
          REASON: {E('inputs.reason')}
          REPO: {E('github.repository')}
        run: |
          set -euo pipefail
          [[ "$VERSION" =~ ^[0-9]+\\.[0-9]+\\.[0-9]+$ ]] || {{ echo "::error::version debe ser X.Y.Z"; exit 1; }}
          [[ "$PLATFORM" =~ ^(android|ios)$ ]] || {{ echo "::error::platform inválida"; exit 1; }}
          (( ${{#REASON}} >= 10 )) || {{ echo "::error::reason obligatorio (mín. 10 caracteres)"; exit 1; }}
          gh release download "v$VERSION" --repo "$REPO" --pattern "build-info-$PLATFORM.json" --dir bi
          echo "build=$(jq -r .buildNumber "bi/build-info-$PLATFORM.json")" >> "$GITHUB_OUTPUT"
          {{ echo "### Halt $PLATFORM v$VERSION"; echo "> $REASON"; }} >> "$GITHUB_STEP_SUMMARY"

  halt:
    name: Detener rollout {E('inputs.platform')}
    needs: [config, resolve]
    permissions:
      contents: read
      id-token: write
      actions: read
    uses: {wf('mobile-distribute')}
    with:
      stage: halt
      platform: {E('inputs.platform')}
      service-name: {C('service-name')}
      bundle-id: {E("inputs.platform == 'android' && inputs.android-package || inputs.ios-bundle-id")}
      version-name: {E('inputs.version')}
      build-number: {E('needs.resolve.outputs.build-number')}
      port-enabled: {E("needs.config.outputs.port-enabled == 'true'")}
{secrets_block([(s, s) for s in STORE_SECRETS] + PORT)}"""
open(f'{OUT}/pipeline-mobile-rollback.yml', 'w').write(mob_rb)
print('ok')

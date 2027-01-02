#!/usr/bin/env python3
"""Genera los orquestadores workflow-*.yml de platform-workflows (uno por plataforma y job del pipeline).
Uso: python3 scripts/generate-orchestrators.py && actionlint .github/workflows/workflow-*.yml
Editar aquí (no a mano en los YAML) para mantener las variantes consistentes."""
import os
import re

A = 'main'
W = 'main'
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.github', 'workflows')
E = lambda x: '${{ ' + x + ' }}'
C = lambda k: E(f'needs.validation.outputs.{k}')
R = lambda k: E(f'__RUNNER_{k}__')
MS = '["java","nodejs","golang"]'
NAMES = {'aks': 'workflow-backend-ms-aks', 'ocp': 'workflow-backend-ms-ocp', 'app': 'workflow-backend-ms-appservice', 'fn': 'workflow-backend-fun',
         'android': 'workflow-mobile-android', 'ios': 'workflow-mobile-ios', 'react-native': 'workflow-mobile-react-native'}
MOBILE = '["android","ios","react-native"]'


_STEPS = re.compile(r'^(\s*)steps:\s*(#.*)?$')
_HEADER = re.compile(r'^\s*# [^\s-]')


def _indent(line):
    return len(line) - len(line.lstrip(' '))


def step_gap(text):
    out = []
    steps_indent = None
    item_indent = None
    for line in text.split('\n'):
        stripped = line.strip()
        indent = _indent(line)
        if steps_indent is not None and stripped and not stripped.startswith('#') and indent <= steps_indent:
            steps_indent = None
        if steps_indent is not None and stripped:
            is_item = stripped == '-' or stripped.startswith('- ')
            is_commented_item = re.match(r'#\s?- ', stripped) is not None
            if item_indent is None and (is_item or is_commented_item):
                item_indent = indent
            if indent == item_indent and (is_item or is_commented_item):
                k = len(out)
                while k > 0 and _HEADER.match(out[k - 1]) and _indent(out[k - 1]) == item_indent:
                    k -= 1
                if k > 0 and out[k - 1].strip() and not _STEPS.match(out[k - 1]):
                    out.insert(k, '')
        m = _STEPS.match(line)
        if m:
            steps_indent = len(m.group(1))
            item_indent = None
        out.append(line)
    return '\n'.join(out)


_APP_USES = re.compile(r'^\s*(-\s+)?uses:\s*actions/create-github-app-token@')
_KEY = re.compile(r'^(name|id|if|continue-on-error):(\s|$)')
_CALLER_KEY = re.compile(r'^(\s*)([A-Z_]+_APP_PRIVATE_KEY): \$\{\{ secrets\.[A-Z_]+_APP_PRIVATE_KEY \}\}\s*$')
_DECL_KEY = re.compile(r'^(\s*)([A-Z_]+_APP_PRIVATE_KEY):\s*$')
_COMPOSITE_USE = re.compile(r'uses:\s*(\S*/)?(shared/platform-config|shared/platform-secrets-hv|shared/platform-secrets-kv)(@\S+)?\s*$')
_PRIVATE_KEY = re.compile(r'^(\s*)private-key: (.+)$')


_CLIENT = r"[\w.-]*platform-client-id\s*!=\s*''"


def _strip_client_id(cond):
    cond = re.sub(r'\s*&&\s*' + _CLIENT, '', cond)
    cond = re.sub(_CLIENT + r'\s*&&\s*', '', cond)
    return re.sub('^' + _CLIENT + '$', '', cond).strip()


def _indent(line):
    return len(line) - len(line.lstrip(' '))


def _blank_or_comment(line):
    s = line.strip()
    return not s or s.startswith('#')


def _token_steps(lines, composite):
    i = 0
    n = len(lines)
    while i < n:
        if not _APP_USES.match(lines[i]) or lines[i].lstrip().startswith('#'):
            i += 1
            continue
        start = i
        while start >= 0 and not lines[start].lstrip().startswith('- '):
            start -= 1
        item = _indent(lines[start])
        end = i + 1
        while end < n and (_blank_or_comment(lines[end]) or _indent(lines[end]) > item):
            if lines[end].strip().startswith('#') and _indent(lines[end]) <= item:
                break
            end += 1
        while end > i + 1 and not lines[end - 1].strip():
            end -= 1
        step = lines[start:end]
        keys = {}
        cur = None
        for k, raw in enumerate(step):
            if k == 0:
                body = raw.lstrip()[2:]
            elif raw.strip() and _indent(raw) == item + 2:
                body = raw[item + 2:]
            else:
                if cur and raw.strip() and _indent(raw) > item + 2:
                    keys[cur].append(raw[item + 2:])
                continue
            m = _KEY.match(body)
            cur = m.group(1) if m else None
            if cur:
                keys[cur] = [body]
        pad = ' ' * item
        commented = [pad + '# ' + l[item:] if l.strip() else l for l in step]
        name = keys.get('name', ['name: Token'])
        new = [pad + '- ' + name[0]] + [pad + '  ' + l for l in name[1:]]
        for k in ('id', 'if', 'continue-on-error'):
            block = keys.get(k, [])
            if k == 'if' and len(block) == 1:
                cond = _strip_client_id(block[0][3:].strip())
                block = ['if: ' + cond] if cond else []
            for l in block:
                new.append(pad + '  ' + l)
        if composite:
            new.append(pad + '  shell: bash')
        new.append(pad + '  env:')
        new.append(pad + '    GH_TOKEN: ${{ ' + ('inputs.github-token' if composite else 'secrets.GH_TOKEN') + ' }}')
        new.append(pad + '  run: |')
        new.append(pad + '    echo "token=$GH_TOKEN" >> "$GITHUB_OUTPUT"')
        new.append(pad + r'''    if [[ -n "$GH_TOKEN" ]]; then printf '\033[32m[OK]\033[0m   %s\n' "Token disponible"; else printf '\033[33m[WARN]\033[0m %s\n' "Token vacío: revisa el secreto GH_TOKEN"; fi''')
        lines[start:end] = commented + [''] + new
        n = len(lines)
        i = start + len(commented) + 1 + len(new)
    return lines


def _has_sibling(lines, i, ind, key='GH_TOKEN:'):
    for step in (-1, 1):
        k = i + step
        while 0 <= k < len(lines):
            l = lines[k]
            if l.strip() and _indent(l) < ind:
                break
            if _indent(l) == ind and l.strip().startswith(key):
                return True
            k += step
    return False


def _plumbing(lines):
    res = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        res.append(line)
        if line.lstrip().startswith('#'):
            i += 1
            continue
        m = _CALLER_KEY.match(line)
        if m:
            if not _has_sibling(lines, i, len(m.group(1))) and not _has_sibling(res, len(res) - 1, len(m.group(1))):
                res.append(m.group(1) + 'GH_TOKEN: ${{ secrets.GH_TOKEN }}')
            i += 1
            continue
        m = _DECL_KEY.match(line)
        if m:
            ind = len(m.group(1))
            j = i + 1
            while j < n and lines[j].strip() and _indent(lines[j]) > ind:
                res.append(lines[j])
                j += 1
            if not _has_sibling(lines, i, ind) and not _has_sibling(res, len(res) - 1, ind):
                res.append(' ' * ind + 'GH_TOKEN:')
                res.append(' ' * (ind + 2) + 'description: "Token de GitHub (reemplazo temporal de la GitHub App de plataforma)."')
                res.append(' ' * (ind + 2) + 'required: false')
            i = j
            continue
        i += 1
    return res


def _composite_callers(lines):
    res = []
    in_step = None
    for idx, line in enumerate(lines):
        res.append(line)
        if line.lstrip().startswith('#'):
            continue
        s = line.strip()
        if s.startswith('- '):
            in_step = _indent(line)
        if _COMPOSITE_USE.search(line):
            in_step = ('composite', _indent(line) - (2 if s.startswith('- ') else 0))
            continue
        if isinstance(in_step, tuple):
            m = _PRIVATE_KEY.match(line)
            if m and _indent(line) > in_step[1] and not _has_sibling(lines, idx, _indent(line), 'github-token:'):
                res.append(m.group(1) + 'github-token: ' + ('unused' if m.group(2).strip() == 'unused' else '${{ secrets.GH_TOKEN }}'))
                in_step = None
    return res


def _composite_inputs(text):
    for key in ('platform-client-id', 'private-key'):
        text = re.sub(r'(\n  ' + key + r':\n    description: [^\n]*\n    required: )true', r'\1false', text)
    if '\n  github-token:\n' not in text:
        text = text.replace('\n  config-ref:\n', '\n  github-token:\n    description: "Token de GitHub con lectura de platform-workflows (reemplazo temporal de la GitHub App)."\n    required: false\n    default: ""\n  config-ref:\n', 1)
    return text


def transform(text, composite=False, composite_def=False):
    if composite_def:
        text = _composite_inputs(text)
    lines = text.split('\n')
    lines = _token_steps(lines, composite)
    if not composite:
        lines = _plumbing(lines)
    lines = _composite_callers(lines)
    return '\n'.join(lines)


SP_WORKFLOWS = ('backend-ms-aks-deploy', 'backend-ms-ocp-deploy', 'backend-ms-appservice-deploy', 'backend-fun-deploy', 'backend-api-deploy', 'backend-api-publish', 'chaos-backend-ms',
                'testing-backend-ms-regression', 'testing-backend-ms-performance', 'testing-backend-fun-regression',
                'testing-backend-fun-performance')
_JOB = re.compile(r'\n  ([a-z0-9-]+):\n((?:    .*\n|\n)+?)(?=\n  [a-z0-9-]+:\n|\Z)')
_SP_ENV = {'dev': 'DEV', 'qa': 'QA', 'prod': 'PROD'}


def vault_secret(prefix, s):
    """AppRole de Vault del repo: <PREFIJO>_<vault-key>_<s>, con vault-key del catálogo config/vault-approles.yml."""
    p = f"'{prefix}'" if prefix.isupper() else prefix
    return f"secrets[format('{{0}}_{{1}}_{s}', {p}, needs.validation.outputs.vault-key)]"


def _sp_vault(env, s):
    if env in _SP_ENV:
        return E(vault_secret(_SP_ENV[env], s))
    if env == E('inputs.environment'):
        return E(vault_secret("inputs.environment == 'prod' && 'PROD' || (inputs.environment == 'qa' && 'QA' || 'DEV')", s))
    return E(vault_secret('QA', s))


def service_principal(text):
    head = text.split('\njobs:')[0]
    app = E('inputs.app-config || github.event.repository.name') if '\n      app-config:\n' in head else E('github.event.repository.name')

    def job(m):
        body = m.group(2)
        u = re.search(r'uses: cvch29/platform-workflows/\.github/workflows/([a-z0-9-]+)\.yml@', body)
        if not u or u.group(1) not in SP_WORKFLOWS:
            return m.group(0)
        e = re.search(r'\n      environment: (.*)\n', '\n' + body)
        env = e.group(1) if e else 'qa'
        body = body.replace('    with:\n', f'    with:\n      secrets-provider: {SECRETS_PROVIDER}\n      app-config: {app}\n', 1)
        add = ''.join(f'      {s}: {_sp_vault(env, s)}\n' for s in ('VAULT_ROLE_ID', 'VAULT_SECRET_ID'))
        if '\n      GH_TOKEN: ' not in '\n' + body and 'PLATFORM_APP_PRIVATE_KEY' not in body:
            add += f"      GH_TOKEN: {E('secrets.GH_TOKEN')}\n"
        assert '    secrets:\n' in body, m.group(1)
        body = body.replace('    secrets:\n', '    secrets:\n' + add, 1)
        return f'\n  {m.group(1)}:\n{body}'
    return _JOB.sub(job, text)


RUNNER_WORKFLOWS = {
    'backend-ms-aks-build': 'build', 'mobile-android-package': 'build', 'mobile-react-native-android-package': 'build',
    'quality-backend-ms': 'quality', 'quality-library': 'quality', 'quality-mobile-android': 'quality',
    'quality-mobile-react-native': 'quality',
    'security-backend-fun': 'security', 'security-backend-ms': 'security', 'security-dast': 'security',
    'security-library': 'security', 'security-mobile-android': 'security', 'security-mobile-ios': 'security',
    'security-mobile-react-native': 'security',
    'chaos-backend-ms': 'test', 'chaos-mobile': 'test', 'testing-backend-fun-performance': 'test',
    'testing-backend-fun-regression': 'test', 'testing-backend-ms-performance': 'test',
    'testing-backend-ms-regression': 'test', 'testing-mobile-android': 'test', 'testing-mobile-ios': 'test',
    'backend-fun-deploy': 'deploy', 'backend-ms-aks-deploy': 'deploy', 'backend-ms-appservice-deploy': 'deploy',
    'backend-ms-ocp-deploy': 'deploy', 'mobile-android-distribute': 'deploy', 'mobile-ios-distribute': 'deploy',
}


def runner_input(text):
    """Los workflows de dominio sin runner propio reciben el runner de su tipo de job (variables RUNNER_<TIPO>)."""
    def job(m):
        body = m.group(2)
        u = re.search(r'uses: cvch29/platform-workflows/\.github/workflows/([a-z0-9-]+)\.yml@[^\n]*\n', body)
        if not u or u.group(1) not in RUNNER_WORKFLOWS or '\n      runner: ' in '\n' + body:
            return m.group(0)
        line = f"      runner: {R(RUNNER_WORKFLOWS[u.group(1)])}\n"
        if '    with:\n' in body:
            body = body.replace('    with:\n', '    with:\n' + line, 1)
        else:
            body = body.replace(u.group(0), u.group(0) + '    with:\n' + line, 1)
        return f'\n  {m.group(1)}:\n' + body
    return _JOB.sub(job, text)


def env_var(name, env):
    """Variable por ambiente (repo u organización) que el orquestador pasa directo; la valida el job que la usa."""
    if env in ('dev', 'qa', 'prod'):
        return E(f'vars.{name}_{env.upper()}')
    return E(f"inputs.environment == 'prod' && vars.{name}_PROD || (inputs.environment == 'qa' && vars.{name}_QA || vars.{name}_DEV)")


def registry(env):
    """ACR: ACR_LOGIN_SERVER_PROD en prod si existe; si no, ACR_LOGIN_SERVER."""
    if env == 'prod':
        return E('vars.ACR_LOGIN_SERVER_PROD || vars.ACR_LOGIN_SERVER')
    if env in ('dev', 'qa'):
        return E('vars.ACR_LOGIN_SERVER')
    return E("inputs.environment == 'prod' && vars.ACR_LOGIN_SERVER_PROD || vars.ACR_LOGIN_SERVER")


AKS_RG = lambda env: env_var('AKS_RESOURCE_GROUP', env)
AKS_CL = lambda env: env_var('AKS_CLUSTER_NAME', env)
FUNC_RG = lambda env: env_var('FUNC_RESOURCE_GROUP', env)
CHARTS_REF = E("vars.PLATFORM_CHARTS_REF || 'v2.2.0'")
TESTING_REF = E("vars.PLATFORM_TESTING_REF || 'main'")
CHAOS_REF = E("vars.PLATFORM_CHAOS_REF || 'main'")


RUNNER_FALLBACK = {'default': "'ubuntu-24.04'", 'macos': "'macos-15'"}


def runner_expr(kind, env):
    """Runner del tipo de job desde vars: RUNNER_<TIPO>_<AMBIENTE>, RUNNER_<TIPO> y, en los tipos Linux, RUNNER_DEFAULT."""
    k = kind.upper()
    if env in ('dev', 'qa', 'prod'):
        chain = [f'vars.RUNNER_{k}_{env.upper()}']
    else:
        chain = [f"(inputs.environment == '{e}' && vars.RUNNER_{k}_{e.upper()})" for e in ('prod', 'qa', 'dev')]
    chain.append(f'vars.RUNNER_{k}')
    if kind not in RUNNER_FALLBACK:
        return ' || '.join(chain) + ' || ' + runner_expr('default', env)
    return ' || '.join(chain + [RUNNER_FALLBACK[kind]])


def emit(path, text):
    name = os.path.basename(path)
    if name.startswith('workflow-'):
        text = runner_input(service_principal(text))
        suffix = name[:-len('.yml')].rsplit('-', 1)[1]
        env = {'pr': 'dev', 'feat': 'dev', 'rollback': None}.get(suffix, suffix)
        text = re.sub(r'__RUNNER_([a-z]+)__', lambda m: runner_expr(m.group(1), env), text)
        assert '__RUNNER_' not in text, name
    with open(path, 'w', encoding='utf-8') as f:
        f.write(step_gap(transform(text)))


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


def header(name, inputs):
    return f"""name: {name}

on:
  workflow_call:
    inputs:
{inputs}
permissions:
  contents: read

jobs:
"""


def validation_job(job, dominio, stack=None, extra=''):
    """Job ÚNICO de validación: contexto + configuración + ejecutor + environments + versión (+ readiness en prod)."""
    s = f"\n      stack: {stack}" if isinstance(stack, str) else ''
    return f"""  validation:
    name: Validate
    permissions:
      contents: read
      actions: read
      pull-requests: read
    uses: {wf('shared-validation')}
    with:
      workflow: {job}
      dominio: {dominio}{s}
      service-name: {E('inputs.service-name')}
{extra}    secrets: inherit
"""


def secrets_block(items):
    return '    secrets:\n' + ''.join(f'      {k}: {E(v if v.startswith("secrets[") else "secrets." + v)}\n' for k, v in items)


AZ_NONPROD = lambda client: [('AZURE_CLIENT_ID', client), ('AZURE_TENANT_ID', 'AZURE_TENANT_ID'),
                             ('AZURE_SUBSCRIPTION_ID', 'AZURE_SUBSCRIPTION_ID_NONPROD')]
AZ_PROD = lambda client: [('AZURE_CLIENT_ID', client), ('AZURE_TENANT_ID', 'AZURE_TENANT_ID'),
                          ('AZURE_SUBSCRIPTION_ID', 'AZURE_SUBSCRIPTION_ID_PROD')]
PLAT = [('PLATFORM_APP_PRIVATE_KEY', 'PLATFORM_APP_PRIVATE_KEY')]
ARTIFACT = [('ARTIFACT_USERNAME', 'ARTIFACT_USERNAME'), ('ARTIFACT_PASSWORD', 'ARTIFACT_PASSWORD'), ('GH_PACKAGES_TOKEN', 'GH_PACKAGES_TOKEN')]
SONAR = [('SONAR_TOKEN', 'SONAR_TOKEN')]
NOTIFY = [('JIRA_API_TOKEN', 'JIRA_API_TOKEN'), ('TEAMS_WEBHOOK_URL', 'TEAMS_WEBHOOK_URL')]
APP_CHANGED = "needs.validation.outputs.app == 'true'"
CLIENT_ID = E("vars.PLATFORM_APP_CLIENT_ID")

CHERRY_PICK_JOB = f"""
  cherry-pick:
    name: Cherry-pick
    needs: validation
    if: github.event_name == 'push' && {APP_CHANGED} && needs.validation.outputs.cherry-pick == 'true'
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
      stack: {C('stack')}
      macos-runner: {R('macos')}
"""


def security_job(wfname, with_lines='', contents='read', artifacts=False, extra_secrets=()):
    """PR: SAST CodeQL + SCA (+ mobsfscan en mobile) con el reusable de la plataforma (security-<plataforma>).
    contents='write' cuando el reusable envía el árbol de dependencias al Dependency Graph (Gradle / Android). backend-ms envía el de Maven con GH_TOKEN y mantiene contents: read."""
    w = f"    with:\n{with_lines}" if with_lines else ''
    c = 'write' if contents == 'write' else 'read'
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
{w}{secrets_block(ARTIFACT + list(extra_secrets)) if artifacts else ''}"""




def ms_build_job(version_expr, needs='[validation]', environments='dev', cond=None, target='aks', ref='', job='dev', helm=True):
    """Job ÚNICO de empaquetado (dev / release / prod desde el tag certificado): runtime → IaC (Helm por ambiente + Kyverno + Hadolint) → imagen
    publicada en ACR con SBOM + firma. Pruebas y Sonar corren en el PR (quality-backend-ms)."""
    c = f'\n    if: {cond}' if cond else ''
    r = f"\n      ref: {ref}" if ref else ''
    az = AZ_PROD('AZURE_CLIENT_ID_CI_PROD') if ref else AZ_NONPROD('AZURE_CLIENT_ID_CI')
    h = '' if helm else '\n      helm-checks: false'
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
      stack: {C('stack')}{BUILD_TASK}
      service-name: {E('inputs.service-name')}
      version: {version_expr}
      publish: true
      environments: {environments}{h}
      runner: {R('build')}
      platform-client-id: {CLIENT_ID}
      platform-charts-ref: {CHARTS_REF}
      registry: {registry('prod' if job == 'prod' else 'dev')}{r}
      app-config: {E('inputs.app-config || github.event.repository.name')}
      config-environment: {CONFIG_ENV[job]}
      secrets-provider: {SECRETS_PROVIDER}
{secrets_block(ARTIFACT + PLAT + az + VAULT(job))}"""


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
      stack: {C('stack')}{BUILD_TASK}
      service-name: {E('inputs.service-name')}
      version: {C('label')}
      runner: {R('quality')}
      sonar-host-url: {E('vars.SONAR_HOST_URL')}
      sonar-project-key: {C('sonar-project-key')}
      platform-client-id: {CLIENT_ID}
{secrets_block(SONAR + ARTIFACT + PLAT)}"""


def ms_deploy_config_job(cond=None):
    """Solo PR / nocturno / manual: values dev/qa/prod contra el chart y los values GitOps. En dev, release y prod lo valida el build."""
    c = f'\n    if: {cond}' if cond else ''
    return f"""
  deploy-config:
    name: Deploy config
    needs: validation{c}
    permissions:
      contents: read
    uses: {wf('deploy-config-backend-ms')}
    with:
      service-name: {E('inputs.service-name')}
      environments: dev qa prod
      runner: {R('deploy')}
      platform-client-id: {CLIENT_ID}
      platform-charts-ref: {CHARTS_REF}
{secrets_block(PLAT)}"""


def ms_deploy_job(jid, name, env, needs, tag_expr, client, cond=None):
    c = f'\n    if: {cond}' if cond else ''
    sec = (AZ_NONPROD(client) if client else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]) + PLAT \
        + [('DYNATRACE_API_TOKEN', 'DYNATRACE_API_TOKEN')]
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
      service-name: {E('inputs.service-name')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      image-tag: {tag_expr}
      test-suite: {E('inputs.test-suite')}
      aks-resource-group: {AKS_RG(env)}
      aks-cluster-name: {AKS_CL(env)}
      registry: {registry(env)}
      platform-client-id: {CLIENT_ID}
      testing-ref: {TESTING_REF}
{secrets_block(sec)}"""


APIM_ENABLED = False
API_CONTRACT_ENABLED = False


def api_publish_job(jid, env, needs, url_expr, tag_expr, client):
    job = _api_publish_job(jid, env, needs, url_expr, tag_expr, client)
    return job if APIM_ENABLED else ""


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
      api-id: {E('inputs.service-name')}
      api-path: {E('inputs.api-path')}
      service-url: {url_expr}
      version-label: {tag_expr}
      apim-resource-group: {E('vars.APIM_RESOURCE_GROUP')}
      apim-name-prefix: {E('vars.APIM_NAME_PREFIX')}
{secrets_block(sec)}"""


def regression_job(jid, name, env, needs, client, mode='port-forward', base_url='', function_app=False):
    """port-forward: backend-ms en AKS (testing-backend-ms-regression) · url: Function App (testing-backend-fun-regression)."""
    if mode == 'url':
        fn = (f"\n      function-app: func-{E('inputs.service-name')}-{env}\n      function-resource-group: {FUNC_RG(env)}"
              if function_app else '')
        uses, target = wf('testing-backend-fun-regression'), f"\n      base-url: {base_url}{fn}"
        sec = (AZ_NONPROD(client) if function_app else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]) + PLAT
    else:
        uses = wf('testing-backend-ms-regression')
        target = f"""
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      aks-resource-group: {AKS_RG(env)}
      aks-cluster-name: {AKS_CL(env)}"""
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
      service-name: {E('inputs.service-name')}
      test-suite: {E('inputs.test-suite')}{target}
      platform-client-id: {CLIENT_ID}
      testing-ref: {TESTING_REF}
{secrets_block(sec)}"""


def perf_job(needs, target_url=''):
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
      service-name: {E('inputs.service-name')}{t}
      script: {E('inputs.k6-script')}
      profile: {E('inputs.k6-profile')}
      aks-resource-group: {AKS_RG('qa')}
      aks-cluster-name: {AKS_CL('qa')}
      platform-client-id: {CLIENT_ID}
      testing-ref: {TESTING_REF}
{secrets_block(AZ_NONPROD('AZURE_CLIENT_ID_QA') + PLAT)}"""


def dast_job(needs, url):
    return f"""
  dast-qa:
    name: DAST qa
    needs: [validation, {needs}]
    permissions:
      contents: read
      id-token: write
    uses: {wf('security-dast')}
    with:
      target-url: {url}
      scan-type: api
      openapi-path: {C('openapi-path')}
      openapi-file: {E('inputs.openapi-path || needs.validation.outputs.openapi-file')}
{secrets_block([('FORTIFY_SSC_TOKEN', 'FORTIFY_SSC_TOKEN'), ('FORTIFY_FOD_CLIENT_SECRET', 'FORTIFY_FOD_CLIENT_SECRET')])}"""


def perf_dev_job(needs):
    return f"""
  performance-dev:
    name: Performance dev
    needs: {needs}
    permissions:
      contents: read
      id-token: write
    uses: {wf('testing-backend-ms-performance')}
    with:
      environment: dev
      service-name: {E('inputs.service-name')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      script: {E("inputs.k6-script || format('performance/{0}/load-test.js', inputs.service-name)")}
      profile: {E('inputs.k6-profile')}
      aks-resource-group: {AKS_RG('dev')}
      aks-cluster-name: {AKS_CL('dev')}
      platform-client-id: {CLIENT_ID}
      testing-ref: {TESTING_REF}
{secrets_block(AZ_NONPROD('AZURE_CLIENT_ID_DEV') + PLAT)}"""


def chaos_dev_job(needs):
    return f"""
  chaos-dev:
    name: Chaos dev
    needs: {needs}
    if: ${{{{ !cancelled() && needs.deploy-dev.result == 'success' }}}}
    permissions:
      contents: read
      id-token: write
    uses: {wf('chaos-backend-ms')}
    with:
      environment: dev
      experiments: {E('inputs.chaos-experiments')}
      service-name: {E('inputs.service-name')}
      service-port: {E('inputs.service-port')}
      probe-path: {E('inputs.chaos-probe-path')}
      target-namespace: {E('inputs.namespace')}
      aks-resource-group: {AKS_RG('dev')}
      aks-cluster-name: {AKS_CL('dev')}
      platform-client-id: {CLIENT_ID}
      chaos-ref: {CHAOS_REF}
{secrets_block(AZ_NONPROD('AZURE_CLIENT_ID_DEV') + PLAT)}"""


def dast_pf_job(jid, name, env, needs, client):
    vault = _SP_ENV[env]
    return f"""
  {jid}:
    name: {name}
    needs: {needs}
    permissions:
      contents: read
      id-token: write
    uses: {wf('security-dast')}
    with:
      target-mode: port-forward
      scan-type: api
      openapi-path: {C('openapi-path')}
      openapi-file: {E('inputs.openapi-path || needs.validation.outputs.openapi-file')}
      zap-max-minutes: "10"
      zap-threads: "5"
      environment: {env}
      service-name: {E('inputs.service-name')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      aks-resource-group: {AKS_RG(env)}
      aks-cluster-name: {AKS_CL(env)}
      secrets-provider: {SECRETS_PROVIDER}
      app-config: {E('inputs.app-config || github.event.repository.name')}
{secrets_block(AZ_NONPROD(client) + [('GH_TOKEN', 'GH_TOKEN')] + [(x, vault_secret(vault, x)) for x in ('VAULT_ROLE_ID', 'VAULT_SECRET_ID')])}"""


def gates_job(needs, results, tag='needs.validation.outputs.tag', anchor='deploy-qa'):
    env_lines = ''.join(f'          {k.upper().replace("-", "_")}: {E(f"needs.{k}.result")}\n' for k in results)
    keys = ' '.join(f'"{k}=${k.upper().replace("-", "_")}"' for k in results)
    props = ', '.join(f'"{k.replace("-qa", "")}": "{E(f"needs.{k}.result")}"' for k in results)
    return f"""
  gates:
    name: QA gates
    if: always() && needs.{anchor}.result == 'success'
    needs: {needs}
    runs-on: {R('default')}
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      passed: {E('steps.eval.outputs.passed')}
    steps:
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
            printf '\\033[36m[INFO]\\033[0m %s\\n' "Gate $k: $v"
            [[ "$v" == "success" || ( "$v" == "skipped" && "$k" =~ ^(performance-qa|chaos-qa)$ ) ]] || PASSED=false
          done
          echo "passed=$PASSED" >> "$GITHUB_OUTPUT"
          [[ "$PASSED" != "true" ]] || printf '\\033[32m[OK]\\033[0m   %s\\n' "Gates de qa aprobados: el rc puede liberarse"
          [[ "$PASSED" == "true" ]] || {{ echo "::error::Gates de qa no aprobados: el rc no puede liberarse"; exit 1; }}
"""


def tag_rc_job(needs, assets_artifact='', kind='image'):
    a = f"\n      assets-artifact: {assets_artifact}" if kind == 'assets' else ''
    return f"""
  tag-rc:
    name: Tag RC
    needs: {needs}
    permissions:
      contents: read
      actions: read
    uses: {wf('platform-release-rc')}
    with:
      tag: {E('needs.validation.outputs.tag')}{a}
      platform-client-id: {CLIENT_ID}
{secrets_block(PLAT)}"""


def release_gate_job(kind, needs='[validation, gates]', cond="needs.gates.outputs.passed == 'true'"):
    """Último job de TODO release (platform-release-gate): hallazgos de SAST/SCA -> aprobación de seguridad (security-approval,
    solo si los hay) -> sign-off de QA (release-approval; acepta también el Quality Gate de Sonar) -> tag final vX.Y.Z
    sobre el commit del rc (Function / móvil: con los assets del rc) y Release en pre-release (App de plataforma).
    El tag final es la versión certificada: workflow-*-prod solo despliega esos tags."""
    c = f'\n    if: {cond}' if cond else ''
    sec = PLAT + NOTIFY
    return f"""
  release-gate:
    name: Release gate
    needs: {needs}{c}
    permissions:
      contents: read
    uses: {wf('platform-release-gate')}
    with:
      tag: {E("format('v{0}', needs.validation.outputs.version)")}
      source-rc-tag: {E('needs.validation.outputs.tag')}
      service-name: {E('inputs.service-name')}
      artifact-kind: {kind}
      platform-client-id: {CLIENT_ID}
{secrets_block(sec)}"""



APP_CONFIG_IN = inp('app-config', 'Configuración de plataforma de la app en platform-workflows (env-vars/apps/<app-config>.yml, secrets-<proveedor>/apps/<app-config>.yml). Vacío = el nombre del repo.', req=False, default='')
SECRETS_PROVIDER = E("vars.SECRETS_PROVIDER || 'hv'")
CONFIG_ENV = {'dev': 'desarrollo', 'release': 'calidad', 'prod': 'produccion'}
VAULT_ENV = {'dev': 'DEV', 'release': 'QA', 'prod': 'PROD'}
VAULT = lambda job: [(s, vault_secret(VAULT_ENV[job], s)) for s in ('VAULT_ROLE_ID', 'VAULT_SECRET_ID')]
def build_task_in(what, same=True):
    return inp('build-task', f'{what}, solo los que DevSecOps permite para el ambiente, la vertical y el repo (platform-actions/shared/build-task/allowlist.yml). Vacío = el default de esa lista.'
               + (' Usa el mismo en dev, release y prod.' if same else ''), req=False, default='')


BUILD_TASK = f"\n      build-task: {E('inputs.build-task')}"
MS_BUILD_TASK_IN = build_task_in('Task de build (java: goals y perfiles de Maven · nodejs: scripts npm · golang: build …)')
MS_PR_TASK_IN = build_task_in('Task de build y pruebas (java: goals y perfiles de Maven · nodejs: scripts npm · golang: test …)', False)
FN_PR_TASK_IN = build_task_in('Comando de pruebas (pytest y sus argumentos)', False)
LIB_PR_TASK_IN = build_task_in('Task de build y pruebas (maven: goals · gradle y android: tasks · npm: scripts; ios: test -scheme <ios-scheme>)', False)
ANDROID_BUILD_TASK_IN = build_task_in('Tasks de Gradle que generan el AAB y el APK release de Android')
MOBILE_PR_TASK_IN = {'android': build_task_in('Tasks de Gradle de lint, pruebas, cobertura y build debug', False),
                     'react-native': build_task_in('Scripts npm de verificación', False), 'ios': ''}
COMMON_SVC_IN = (inp('service-name', 'Nombre del servicio: el nombre del repositorio (ej. ms-payments).'))
MS_IN = (MS_BUILD_TASK_IN + COMMON_SVC_IN + APP_CONFIG_IN
         + inp('namespace', 'Namespace del servicio en AKS.')
         + inp('service-port', 'Puerto del Service (1-65535).', 'number', False, '8080')
         + inp('test-suite', 'Carpetas de features Karate separadas por coma (vacío = service-name).', req=False, default='')
         + inp('openapi-path', 'Contrato OpenAPI a publicar en APIM (vacío = no se publica).', req=False, default='')
         + inp('api-path', 'Sufijo público en APIM (ej. orders).', req=False, default=''))

PR_COMMON_IN = (inp('service-name', 'Nombre del servicio: el nombre del repositorio (ej. ms-payments).')
                + inp('ticket-pattern', 'Regex del ticket exigido en título o rama (vacío = no exigir).', req=False, default='[A-Z][A-Z0-9]+-[0-9]+')
                + inp('max-changed-lines', 'Máximo de líneas cambiadas por PR.', 'number', False, '2000')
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
      runner: {R('quality')}
      ticket-pattern: {E('inputs.ticket-pattern')}
      max-changed-lines: {E('inputs.max-changed-lines')}
      require-signed-commits: {E('inputs.require-signed-commits')}
    secrets:
      JIRA_API_TOKEN: {E('secrets.JIRA_API_TOKEN')}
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
API_CONTRACT_JOB = API_CONTRACT_JOB if API_CONTRACT_ENABLED else ""


def pr_security_job(ios_scheme=False):
    extra = f"\n      ios-scheme: {E('inputs.ios-scheme')}" if ios_scheme else ''
    job = security_code_job('validation').replace("    needs: validation\n", f"    needs: validation\n    if: {APP_CHANGED}\n")
    return job.rstrip('\n') + extra + '\n'


PR_ANALYSIS_IF = E(f"!cancelled() && needs.validation.result == 'success' && (needs.pr-lint.result == 'success' || needs.pr-lint.result == 'skipped') && {APP_CHANGED}")


def pr_after_lint(text):
    old = f"    needs: validation\n    if: {APP_CHANGED}\n"
    assert text.count(old) in (2, 3)
    return text.replace(old, f"    needs: [validation, pr-lint]\n    if: {PR_ANALYSIS_IF}\n")


PR_GATE_JOBS = {'validation': 'Validate', 'pr-lint': 'PR lint', 'quality': 'Quality', 'deploy-config': 'Deploy config', 'security': 'Security'}


def pr_gate_job(needs):
    jobs = ''.join(f"            {k}={PR_GATE_JOBS[k]}\n" for k in needs)
    return f"""
  gate:
    name: PR gate
    if: always()
    needs: [{', '.join(needs)}]
    runs-on: {R('default')}
    timeout-minutes: 3
    permissions:
      contents: read
      actions: read
      pull-requests: write
    steps:
      - name: Check results
        uses: {act('quality/pr-gate')}
        with:
          needs: {E('toJSON(needs)')}
          app-changed: {E('needs.validation.outputs.app')}
          sonar-host-url: {E('vars.SONAR_HOST_URL')}
          sonar-project-key: {C('sonar-project-key')}
          github-token: {E('github.token')}
          jobs: |
{jobs}"""


RELEASE_INPUT_DEFAULTS = {'allow-breaking': 'false', 'ios-sources': 'Sources', 'ios-tests': 'Tests'}
RELEASE_ANALYSIS = ('quality', 'security', 'api-contract')


def _job_block(text, job):
    m = re.search(rf'\n  {re.escape(job)}:\n.*?(?=\n  [a-z0-9-]+:\n|\Z)', text, re.S)
    return m.group(0) if m else ''


def release_analysis(pr_text):
    out = ''
    for j in RELEASE_ANALYSIS:
        b = _job_block(pr_text, j)
        if not b:
            continue
        b = b.replace(f"    needs: [validation, pr-lint]\n    if: {PR_ANALYSIS_IF}\n", "    needs: validation\n")
        b = b.replace(f"    needs: validation\n    if: {APP_CHANGED}\n", "    needs: validation\n")
        b = b.replace(f"    if: {APP_CHANGED} && ", "    if: ")
        b = b.replace(BUILD_TASK, '')
        for k, v in RELEASE_INPUT_DEFAULTS.items():
            b = b.replace(E(f'inputs.{k}'), v)
        assert 'pr-lint' not in b and APP_CHANGED not in b, j
        if j == 'quality' and _sonar_gated(b):
            assert b.count('    with:\n') == 1, j
            b = b.replace('    with:\n', '    with:\n      quality-gate-mode: report\n', 1)
        out += b
    return out


def _sonar_gated(quality_block):
    return 'sonar-project-key:' in quality_block


def _with_release_gate(rel_text):
    """Security gates corre apenas termina el análisis (en paralelo a qa); el sign-off de QA espera a los dos."""
    blk = _job_block(rel_text, 'release-gate')
    assert blk, 'release-gate'
    m = re.search(r'\n    needs: (\[[^\]]*\]|[a-z0-9-]+)\n', blk)
    needs = m.group(1).strip('[]').split(', ')
    rel_text = rel_text.replace(blk, blk.replace(m.group(0), f"\n    needs: [{', '.join(needs + ['security-gates'])}]\n", 1), 1)
    job = f"""
  security-gates:
    name: Security gates
    needs: [validation, quality, security]
    permissions:
      contents: read
      actions: read
    uses: {wf('platform-security-gate')}
    with:
      source-rc-tag: {E('needs.validation.outputs.tag')}
      sast-findings: {E('needs.security.outputs.sast-findings')}
      sca-findings: {E('needs.security.outputs.sca-findings')}
      security-findings: {E('needs.security.outputs.findings')}
      sonar-quality-gate: {E('needs.quality.outputs.sonar-quality-gate')}
"""
    return rel_text.replace('\n  release-gate:\n', job + '\n  release-gate:\n', 1)


def with_analysis(rel_text, pr_text, before, gated):
    a = release_analysis(pr_text)
    names = [j for j in RELEASE_ANALYSIS if f'\n  {j}:\n' in a and j != 'api-contract']
    assert names and rel_text.count(f'\n  {before}:\n') == 1
    rel_text = rel_text.replace(f'\n  {before}:\n', a + f'\n  {before}:\n', 1)
    blk = _job_block(rel_text, gated)
    m = re.search(r'\n    needs: (\[[^\]]*\]|[a-z0-9-]+)\n', blk)
    cur = m.group(1).strip('[]').split(', ')
    rel_text = rel_text.replace(blk, blk.replace(m.group(0), f"\n    needs: [{', '.join(cur + names)}]\n", 1), 1)
    gated_sec = _sonar_gated(_job_block(a, 'quality')) and bool(_job_block(a, 'security'))
    return _with_release_gate(rel_text) if gated_sec else rel_text


def _ms_pr(helm):
    text = header(f"{NAMES['aks']}-pr", MS_PR_TASK_IN + PR_COMMON_IN + OPENAPI_IN) \
        + validation_job('pr', 'backend-ms') + PR_LINT_JOB \
        + ms_quality_job(cond=APP_CHANGED) + (ms_deploy_config_job(cond=APP_CHANGED) if helm else '') \
        + security_job('security-backend-ms', f"      stack: {C('stack')}\n", artifacts=True, extra_secrets=[('GH_TOKEN', 'GH_TOKEN')]) + API_CONTRACT_JOB \
        + pr_gate_job(['validation', 'pr-lint', 'quality'] + (['deploy-config'] if helm else []) + ['security'])
    return pr_after_lint(text)


ms_pr = _ms_pr(True)
emit(f"{OUT}/{NAMES['aks']}-pr.yml", ms_pr)
emit(f"{OUT}/{NAMES['ocp']}-pr.yml", ms_pr.replace(f"name: {NAMES['aks']}-pr", f"name: {NAMES['ocp']}-pr", 1)
                                                .replace("golang) · AKS.", "golang) · OpenShift (OCP).", 1))
emit(f"{OUT}/{NAMES['app']}-pr.yml", _ms_pr(False).replace(f"name: {NAMES['aks']}-pr", f"name: {NAMES['app']}-pr", 1)
                                                    .replace("golang) · AKS.", "golang) · App Service.", 1))

FN_PR_BUILD = f"""
  quality:
    name: Quality
    needs: validation
    if: {APP_CHANGED}
    permissions:
      contents: read
      pull-requests: read
    uses: {wf('quality-backend-fun')}
    with:{BUILD_TASK}
      runner: {R('quality')}
      sonar-host-url: {E('vars.SONAR_HOST_URL')}
      sonar-project-key: {C('sonar-project-key')}
{secrets_block(SONAR + ARTIFACT)}"""
fn_pr = header(f"{NAMES['fn']}-pr", FN_PR_TASK_IN + PR_COMMON_IN + OPENAPI_IN) \
    + validation_job('pr', 'backend-fun') + PR_LINT_JOB + FN_PR_BUILD \
    + security_job('security-backend-fun') + API_CONTRACT_JOB \
    + pr_gate_job(['validation', 'pr-lint', 'quality', 'security'])
emit(f"{OUT}/{NAMES['fn']}-pr.yml", pr_after_lint(fn_pr))


MS_DEV_TEMP_IN = (inp('k6-script', 'Script k6 en platform-testing-automation (vacío = performance/<servicio>/load-test.js). Temporal: pruebas de carga en dev mientras no hay AKS de qa.', req=False, default='')
                  + inp('k6-profile', 'Perfil de carga (smoke | load | stress | spike).', req=False, default='smoke')
                  + inp('chaos-probe-path', 'Endpoint a mantener durante el caos (vacío = ruta del readiness del workload desplegado).', req=False, default='')
                  + inp('chaos-experiments', 'Lista JSON de plantillas Litmus.', req=False, default='["experiments/web-api/pod-delete.yaml","experiments/web-api/pod-cpu-hog.yaml","experiments/web-api/pod-network-latency.yaml"]'))
ms_dev = header(f"{NAMES['aks']}-dev", MS_IN + MS_DEV_TEMP_IN) + validation_job('dev', 'backend-ms') \
    + ms_build_job(E('needs.validation.outputs.tag'), environments='dev', cond=APP_CHANGED) \
    + ms_deploy_job('deploy-dev', 'Deploy dev', 'dev', '[validation, build]', E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_DEV') \
    + api_publish_job('api-dev', 'dev', '[validation, deploy-dev]', f"http://{E('inputs.service-name')}.{E('inputs.namespace')}.svc.cluster.local:{E('inputs.service-port')}", E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_DEV') \
    + regression_job('regression-dev', 'Regression dev', 'dev', '[validation, deploy-dev]', 'AZURE_CLIENT_ID_DEV') \
    + dast_pf_job('dast-dev', 'DAST dev', 'dev', '[validation, deploy-dev]', 'AZURE_CLIENT_ID_DEV') \
    + perf_dev_job('[validation, deploy-dev, regression-dev]') \
    + chaos_dev_job('[validation, deploy-dev, performance-dev]') \
    + CHERRY_PICK_JOB
emit(f"{OUT}/{NAMES['aks']}-dev.yml", ms_dev)

REL_EXTRA = (inp('k6-script', 'Script k6 en platform-testing-automation.')
             + inp('k6-profile', 'Perfil de carga (smoke | load | stress | spike).', req=False, default='load')
             + inp('run-performance-on-hotfix', 'Ejecutar pruebas de carga/caos también en hotfix/*.', 'boolean', False, 'false'))
ms_rel_in = MS_IN + REL_EXTRA + inp('qa-base-url', 'URL https del servicio en qa (DAST).') \
    + inp('chaos-probe-path', 'Endpoint a mantener durante el caos (vacío = ruta del readiness del workload desplegado).', req=False, default='') \
    + inp('chaos-experiments', 'Lista JSON de plantillas Litmus.', req=False, default='["experiments/web-api/pod-delete.yaml","experiments/web-api/pod-cpu-hog.yaml","experiments/web-api/pod-network-latency.yaml"]')
ms_rel = header(f"{NAMES['aks']}-qa", ms_rel_in) \
    + validation_job('qa', 'backend-ms') \
    + ms_build_job(E('needs.validation.outputs.tag'), environments='qa prod', job='release') \
    + tag_rc_job('[validation, build]') \
    + ms_deploy_job('deploy-qa', 'Deploy qa', 'qa', '[validation, tag-rc]', E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_QA') \
    + api_publish_job('api-qa', 'qa', '[validation, deploy-qa]', f"http://{E('inputs.service-name')}.{E('inputs.namespace')}.svc.cluster.local:{E('inputs.service-port')}", E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_QA') \
    + regression_job('regression-qa', 'Regression qa', 'qa', '[validation, deploy-qa]', 'AZURE_CLIENT_ID_QA') \
    + perf_job('[validation, regression-qa]') + f"""
  chaos-qa:
    name: Chaos qa
    needs: [validation, performance-qa]
    permissions:
      contents: read
      id-token: write
    uses: {wf('chaos-backend-ms')}
    with:
      experiments: {E('inputs.chaos-experiments')}
      service-name: {E('inputs.service-name')}
      service-port: {E('inputs.service-port')}
      probe-path: {E('inputs.chaos-probe-path')}
      target-namespace: {E('inputs.namespace')}
      aks-resource-group: {AKS_RG('qa')}
      aks-cluster-name: {AKS_CL('qa')}
      platform-client-id: {CLIENT_ID}
      chaos-ref: {CHAOS_REF}
{secrets_block(AZ_NONPROD('AZURE_CLIENT_ID_QA') + PLAT)}""" \
    + dast_job('deploy-qa', E('inputs.qa-base-url')) \
    + gates_job('[validation, deploy-qa, regression-qa, performance-qa, chaos-qa, dast-qa]', ['regression-qa', 'performance-qa', 'chaos-qa', 'dast-qa']) \
    + release_gate_job('image')
ms_rel = with_analysis(ms_rel, ms_pr, 'tag-rc', 'tag-rc')
emit(f"{OUT}/{NAMES['aks']}-qa.yml", ms_rel)

PROD_RELEASE_IN = (inp('release-tag', 'Versión certificada por QA a desplegar (vX.Y.Z, creada por el sign-off de release). Vacío = el tag desde el que se ejecutó el workflow.', req=False, default='')
                   + inp('service-name', 'Nombre del servicio: el nombre del repositorio (ej. ms-payments).')
                   + inp('require-merged-to', 'Rama que debe contener el commit de la versión (ej. main). Vacío = no validar.', req=False, default=''))
PROD_COMMON_IN = PROD_RELEASE_IN


def prod_validation(dominio, stack=None):
    """prod: la validación incluye el release readiness de vX.Y.Z (certificada por QA, Release en pre-release de la App,
    rc de origen y, si se pide, integrada en require-merged-to) → final-tag y rc-tag."""
    return validation_job('prod', dominio, stack=stack, extra=f"""      release-tag: {E('inputs.release-tag')}
      require-merged-to: {E('inputs.require-merged-to')}
""")


def rollback_validation(dominio, env_expr=None):
    return validation_job('rollback', dominio, stack=False, extra=f"""      environment: {env_expr or E('inputs.environment')}
      reason: {E('inputs.reason')}
""")


def publish_job(kind, needs, cond, assets=''):
    """Publica el GitHub Release (pre-release -> Latest) SOLO si prod quedó verificado."""
    extra = f"\n      assets-artifact: {assets}" if assets else ''
    return f"""
  publish:
    name: Publish release
    needs: {needs}
    if: {cond}
    permissions:
      contents: read
    uses: {wf('platform-release-publish')}
    with:
      tag: {E('needs.validation.outputs.final-tag')}
      source-rc-tag: {E('needs.validation.outputs.rc-tag')}
      service-name: {E('inputs.service-name')}{extra}
      platform-client-id: {CLIENT_ID}
{secrets_block(PLAT + NOTIFY)}"""


def change_open_job(needs='validation'):
    """Cambio de producción en Ivanti antes del deploy (no-op sin la variable IVANTI_BASE_URL del repo / org)."""
    return f"""
  change-open:
    name: Change (Ivanti)
    needs: {needs}
    permissions:
      contents: read
    uses: {wf('platform-change')}
    with:
      operation: open
      service-name: {E('inputs.service-name')}
      version: {C('final-tag')}
{secrets_block([('IVANTI_API_KEY', 'IVANTI_API_KEY'), ('TEAMS_WEBHOOK_URL', 'TEAMS_WEBHOOK_URL')])}"""


def approval_job(needs, what, env='prod-approval'):
    """Única aprobación de prod: el environment prod-approval tiene los reviewers; build, package y deploy usan prod sin reviewers."""
    return f"""
  approval:
    name: Approval
    needs: {needs}
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    environment:
      name: {env}
      deployment: false
    permissions: {{}}
    steps:
      - name: Approved
        env:
          WHAT: {what}
        run: |
          echo "### Aprobado · $WHAT" >> "$GITHUB_STEP_SUMMARY"
          printf '\\033[32m[OK]\\033[0m   %s\\n' "Aprobado · $WHAT"
"""


def change_close_job(deploys):
    """Cierra el cambio con el resultado de los jobs de deploy de prod y avisa por Teams si falló o no se ejecutó."""
    r = lambda v: ' || '.join(f"needs.{d}.result == '{v}'" for d in deploys)
    result = E(f"({r('failure')}) && 'failure' || (({r('cancelled')}) && 'cancelled' || (({r('success')}) && 'success' || 'skipped'))")
    return f"""
  change-close:
    name: Change close
    needs: [validation, change-open, {', '.join(deploys)}]
    if: always() && needs.validation.result == 'success'
    permissions:
      contents: read
    uses: {wf('platform-change')}
    with:
      operation: close
      service-name: {E('inputs.service-name')}
      version: {C('final-tag')}
      change-id: {E('needs.change-open.outputs.change-id')}
      result: {result}
{secrets_block([('IVANTI_API_KEY', 'IVANTI_API_KEY'), ('TEAMS_WEBHOOK_URL', 'TEAMS_WEBHOOK_URL')])}"""


PUBLISH_IF_BACKEND = ("always() && needs.deploy-prod.result == 'success' && needs.api-prod.result != 'failure' && needs.api-prod.result != 'cancelled'"
                      if APIM_ENABLED else "needs.deploy-prod.result == 'success'")
PUBLISH_NEEDS_BACKEND = '[validation, deploy-prod, api-prod]' if APIM_ENABLED else '[validation, deploy-prod]'
PUBLISH_IF_MOBILE = ("always() && !contains(needs.*.result, 'failure') && !contains(needs.*.result, 'cancelled')"
                     " && (needs.deploy-android.result == 'success' || needs.deploy-ios.result == 'success')")


ms_prod_in = MS_BUILD_TASK_IN + PROD_COMMON_IN + APP_CONFIG_IN + inp('namespace', 'Namespace del servicio en AKS.') \
    + inp('service-port', 'Puerto del Service.', 'number', False, '8080') + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default='') \
    + inp('openapi-path', 'Contrato OpenAPI (vacío = sin APIM).', req=False, default='') + inp('api-path', 'Sufijo público en APIM.', req=False, default='')
ms_prod = header(f"{NAMES['aks']}-prod", ms_prod_in) + prod_validation('backend-ms') \
    + ms_build_job(E('needs.validation.outputs.final-tag'), environments='prod', ref=E('needs.validation.outputs.final-tag'), job='prod') \
    + approval_job('[validation, build]', f"prod {E('inputs.service-name')} {C('final-tag')}") \
    + change_open_job('[validation, approval]') \
    + ms_deploy_job('deploy-prod', 'Deploy prod', 'prod', '[validation, change-open]', E('needs.validation.outputs.final-tag'), None) \
    + api_publish_job('api-prod', 'prod', '[validation, deploy-prod]', f"http://{E('inputs.service-name')}.{E('inputs.namespace')}.svc.cluster.local:{E('inputs.service-port')}", E('needs.validation.outputs.final-tag'), None) \
    + publish_job('image', PUBLISH_NEEDS_BACKEND, PUBLISH_IF_BACKEND) + change_close_job(['deploy-prod'])
emit(f"{OUT}/{NAMES['aks']}-prod.yml", ms_prod)

ms_rb_in = (inp('environment', 'Ambiente a revertir (dev | qa | prod).') + inp('target-version', 'Tag destino (vacío = versión anterior menor desplegada).', req=False, default='')
            + inp('reason', 'Motivo del rollback (incidente / ticket).') + inp('service-name', 'Nombre del servicio: el nombre del repositorio (ej. ms-payments).')
            + inp('namespace', 'Namespace en AKS.') + inp('service-port', 'Puerto del Service.', 'number', False, '8080')
            + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default=''))
ms_rb = header(f"{NAMES['aks']}-rollback", ms_rb_in) + rollback_validation('backend-ms') + f"""
  resolve:
    name: Resolve version
    needs: validation
    runs-on: {R('default')}
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      target-tag: {E('steps.history.outputs.target-tag')}
      source-revision: {E('steps.history.outputs.source-revision')}
    steps:
      - name: Token · GitOps
        id: token
        uses: actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc # v3.4.0
        with:
          client-id: {CLIENT_ID}
          private-key: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
          owner: {E('github.repository_owner')}
          repositories: platform-gitops-aks,{E('github.event.repository.name')}
          permission-contents: read
      - name: Checkout GitOps
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          repository: {E('github.repository_owner')}/platform-gitops-aks
          token: {E('steps.token.outputs.token')}
          path: platform-gitops-aks
          fetch-depth: 0
          persist-credentials: false
      - name: Resolve version
        id: history
        uses: {act('delivery/gitops-history')}
        with:
          gitops-path: platform-gitops-aks
          environment: {E('inputs.environment')}
          service-name: {E('inputs.service-name')}
          target-version: {E('inputs.target-version')}
          github-token: {E('steps.token.outputs.token')}
""" + approval_job('[validation, resolve]', f"rollback {E('inputs.environment')} {E('inputs.service-name')} {E('needs.resolve.outputs.target-tag')}", E("inputs.environment == 'prod' && 'prod-approval' || ''")) + f"""
  rollback:
    name: Rollback {E('inputs.environment')}
    needs: [validation, resolve, approval]
    permissions:
      contents: read
      id-token: write
    uses: {wf('backend-ms-aks-deploy')}
    with:
      environment: {E('inputs.environment')}
      change-type: rollback
      service-name: {E('inputs.service-name')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      image-tag: {E('needs.resolve.outputs.target-tag')}
      source-revision: {E('needs.resolve.outputs.source-revision')}
      test-suite: {E('inputs.test-suite')}
      aks-resource-group: {AKS_RG(None)}
      aks-cluster-name: {AKS_CL(None)}
      registry: {registry(None)}
      platform-client-id: {CLIENT_ID}
      testing-ref: {TESTING_REF}
    secrets:
      AZURE_CLIENT_ID: {E("inputs.environment == 'qa' && secrets.AZURE_CLIENT_ID_QA || (inputs.environment == 'dev' && secrets.AZURE_CLIENT_ID_DEV || '')")}
      AZURE_SUBSCRIPTION_ID: {E("inputs.environment != 'prod' && secrets.AZURE_SUBSCRIPTION_ID_NONPROD || ''")}
      AZURE_TENANT_ID: {E('secrets.AZURE_TENANT_ID')}
      PLATFORM_APP_PRIVATE_KEY: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
"""
emit(f"{OUT}/{NAMES['aks']}-rollback.yml", ms_rb)


def _ocp_azure(env):
    if env == 'dev':
        return secrets_block(AZ_NONPROD('AZURE_CLIENT_ID_DEV')).split('\n', 1)[1]
    if env == 'qa':
        return secrets_block(AZ_NONPROD('AZURE_CLIENT_ID_QA')).split('\n', 1)[1]
    if env == 'prod':
        return f"      AZURE_TENANT_ID: {E('secrets.AZURE_TENANT_ID')}\n"
    cid = E("inputs.environment == 'qa' && secrets.AZURE_CLIENT_ID_QA || (inputs.environment == 'dev' && secrets.AZURE_CLIENT_ID_DEV || '')")
    sub = E("inputs.environment != 'prod' && secrets.AZURE_SUBSCRIPTION_ID_NONPROD || ''")
    return (f"      AZURE_CLIENT_ID: {cid}\n"
            f"      AZURE_SUBSCRIPTION_ID: {sub}\n"
            f"      AZURE_TENANT_ID: {E('secrets.AZURE_TENANT_ID')}\n")


def ocp_deploy_job(jid, env, needs, tag_expr, change='deploy', cond=None):
    c = f'\n    if: {cond}' if cond else ''
    return f"""
  {jid}:
    name: {'Rollback' if change == 'rollback' else 'Deploy'} {env}
    needs: {needs}{c}
    permissions:
      contents: read
      id-token: write
    uses: {wf('backend-ms-ocp-deploy')}
    with:
      environment: {env}
      change-type: {change}
      service-name: {E('inputs.service-name')}
      namespace: {E('inputs.namespace')}
      service-port: {E('inputs.service-port')}
      image-tag: {tag_expr}
      registry: {registry(env)}
      test-suite: {E('inputs.test-suite')}
      platform-client-id: {CLIENT_ID}
    secrets:
      OCP_TOKEN: {E('secrets.OCP_TOKEN')}
{_ocp_azure(env)}      PLATFORM_APP_PRIVATE_KEY: {E('secrets.PLATFORM_APP_PRIVATE_KEY')}
"""


OCP_IN = MS_IN.replace('Namespace del servicio en AKS.', 'Proyecto (namespace) del servicio en OCP.')
ocp_dev = header(f"{NAMES['ocp']}-dev", OCP_IN) \
    + validation_job('dev', 'backend-ms') \
    + ms_build_job(E('needs.validation.outputs.tag'), environments='dev', cond=APP_CHANGED, target='ocp') \
    + ocp_deploy_job('deploy-dev', 'dev', '[validation, build]', E('needs.validation.outputs.tag')) \
    + CHERRY_PICK_JOB
emit(f"{OUT}/{NAMES['ocp']}-dev.yml", ocp_dev)

ocp_rel_in = OCP_IN + inp('qa-base-url', 'URL https del servicio en qa (DAST).')
ocp_rel = header(f"{NAMES['ocp']}-qa", ocp_rel_in) \
    + validation_job('qa', 'backend-ms') \
    + ms_build_job(E('needs.validation.outputs.tag'), environments='qa prod', target='ocp', job='release') \
    + tag_rc_job('[validation, build]') \
    + ocp_deploy_job('deploy-qa', 'qa', '[validation, tag-rc]', E('needs.validation.outputs.tag')) \
    + dast_job('deploy-qa', E('inputs.qa-base-url')) \
    + gates_job('[validation, deploy-qa, dast-qa]', ['dast-qa']) \
    + release_gate_job('image')
ocp_rel = with_analysis(ocp_rel, ms_pr, 'tag-rc', 'tag-rc')
emit(f"{OUT}/{NAMES['ocp']}-qa.yml", ocp_rel)

ocp_prod_in = MS_BUILD_TASK_IN + PROD_COMMON_IN + APP_CONFIG_IN + inp('namespace', 'Proyecto (namespace) del servicio en OCP.') \
    + inp('service-port', 'Puerto del Service.', 'number', False, '8080') + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default='')
ocp_prod = header(f"{NAMES['ocp']}-prod", ocp_prod_in) + prod_validation('backend-ms') \
    + ms_build_job(E('needs.validation.outputs.final-tag'), environments='prod', target='ocp', ref=E('needs.validation.outputs.final-tag'), job='prod') \
    + approval_job('[validation, build]', f"prod {E('inputs.service-name')} {C('final-tag')}") \
    + change_open_job('[validation, approval]') \
    + ocp_deploy_job('deploy-prod', 'prod', '[validation, change-open]', E('needs.validation.outputs.final-tag')) \
    + publish_job('image', '[validation, deploy-prod]', "needs.deploy-prod.result == 'success'") + change_close_job(['deploy-prod'])
emit(f"{OUT}/{NAMES['ocp']}-prod.yml", ocp_prod)

ocp_rb_in = (inp('environment', 'Ambiente a revertir (dev | qa | prod).') + inp('target-version', 'Tag destino ya desplegado antes (vX.Y.Z o rc/dev).')
             + inp('reason', 'Motivo del rollback (incidente / ticket).') + inp('service-name', 'Nombre del servicio: el nombre del repositorio (ej. ms-payments).')
             + inp('namespace', 'Proyecto (namespace) en OCP.') + inp('service-port', 'Puerto del Service.', 'number', False, '8080')
             + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default=''))
ocp_rb = header(f"{NAMES['ocp']}-rollback", ocp_rb_in) + rollback_validation('backend-ms') \
    + approval_job('validation', f"rollback {E('inputs.environment')} {E('inputs.service-name')} {E('inputs.target-version')}", E("inputs.environment == 'prod' && 'prod-approval' || ''")) \
    + ocp_deploy_job('rollback', E('inputs.environment'), '[validation, approval]', E('inputs.target-version'), change='rollback')
emit(f"{OUT}/{NAMES['ocp']}-rollback.yml", ocp_rb)


def app_deploy_job(jid, env, needs, tag_expr, client, change='deploy', cond=None):
    c = f'\n    if: {cond}' if cond else ''
    sec = (AZ_NONPROD(client) if client else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]) + PLAT
    return f"""
  {jid}:
    name: {'Rollback' if change == 'rollback' else 'Deploy'} {env}
    needs: {needs}{c}
    permissions:
      contents: read
      id-token: write
    uses: {wf('backend-ms-appservice-deploy')}
    with:
      environment: {env}
      change-type: {change}
      service-name: {E('inputs.service-name')}
      image-tag: {tag_expr}
      registry: {registry(env)}
      test-suite: {E('inputs.test-suite')}
      platform-client-id: {CLIENT_ID}
      testing-ref: {TESTING_REF}
{secrets_block(sec)}"""


APP_TEST_IN = inp('test-suite', 'Carpetas de features Karate separadas por coma (vacío = service-name).', req=False, default='')
APP_IN = MS_BUILD_TASK_IN + COMMON_SVC_IN + APP_CONFIG_IN + APP_TEST_IN
app_dev = header(f"{NAMES['app']}-dev", APP_IN) \
    + validation_job('dev', 'backend-ms') \
    + ms_build_job(E('needs.validation.outputs.tag'), environments='dev', cond=APP_CHANGED, helm=False) \
    + app_deploy_job('deploy-dev', 'dev', '[validation, build]', E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_DEV') \
    + CHERRY_PICK_JOB
emit(f"{OUT}/{NAMES['app']}-dev.yml", app_dev)

app_rel = header(f"{NAMES['app']}-qa", APP_IN) \
    + validation_job('qa', 'backend-ms') \
    + ms_build_job(E('needs.validation.outputs.tag'), environments='qa prod', job='release', helm=False) \
    + tag_rc_job('[validation, build]') \
    + app_deploy_job('deploy-qa', 'qa', '[validation, tag-rc]', E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_QA') \
    + dast_job('deploy-qa', E('needs.deploy-qa.outputs.url')) \
    + gates_job('[validation, deploy-qa, dast-qa]', ['dast-qa']) \
    + release_gate_job('image')
app_rel = with_analysis(app_rel, ms_pr, 'tag-rc', 'tag-rc')
emit(f"{OUT}/{NAMES['app']}-qa.yml", app_rel)

app_prod_in = MS_BUILD_TASK_IN + PROD_COMMON_IN + APP_CONFIG_IN + APP_TEST_IN
app_prod = header(f"{NAMES['app']}-prod", app_prod_in) + prod_validation('backend-ms') \
    + ms_build_job(E('needs.validation.outputs.final-tag'), environments='prod', ref=E('needs.validation.outputs.final-tag'), job='prod', helm=False) \
    + approval_job('[validation, build]', f"prod {E('inputs.service-name')} {C('final-tag')}") \
    + change_open_job('[validation, approval]') \
    + app_deploy_job('deploy-prod', 'prod', '[validation, change-open]', E('needs.validation.outputs.final-tag'), None) \
    + publish_job('image', '[validation, deploy-prod]', "needs.deploy-prod.result == 'success'") + change_close_job(['deploy-prod'])
emit(f"{OUT}/{NAMES['app']}-prod.yml", app_prod)

app_rb_in = (inp('environment', 'Ambiente a revertir (dev | qa | prod).')
             + inp('target-version', 'Tag destino ya desplegado antes (vX.Y.Z o rc/dev). Vacío en prod = swap inmediato con el slot staging.', req=False, default='')
             + inp('reason', 'Motivo del rollback (incidente / ticket).') + inp('service-name', 'Nombre del servicio: el nombre del repositorio (ej. ms-payments).')
             + APP_TEST_IN)
app_rb = header(f"{NAMES['app']}-rollback", app_rb_in) + rollback_validation('backend-ms') \
    + approval_job('validation', f"rollback {E('inputs.environment')} {E('inputs.service-name')} {E('inputs.target-version')}", E("inputs.environment == 'prod' && 'prod-approval' || ''")) \
    + app_deploy_job('rollback', E('inputs.environment'), '[validation, approval]', E('inputs.target-version'), None, change='rollback').replace(
    f"""    secrets:
      AZURE_TENANT_ID""", f"""    secrets:
      AZURE_CLIENT_ID: {E("inputs.environment == 'qa' && secrets.AZURE_CLIENT_ID_QA || (inputs.environment == 'dev' && secrets.AZURE_CLIENT_ID_DEV || '')")}
      AZURE_SUBSCRIPTION_ID: {E("inputs.environment != 'prod' && secrets.AZURE_SUBSCRIPTION_ID_NONPROD || ''")}
      AZURE_TENANT_ID""")
emit(f"{OUT}/{NAMES['app']}-rollback.yml", app_rb)


def fn_deploy_job(jid, env, needs, version_expr, source, client, change='deploy', cond=None):
    c = f'\n    if: {cond}' if cond else ''
    sec = (AZ_NONPROD(client) if client else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]) + PLAT
    return f"""
  {jid}:
    name: {'Rollback' if change == 'rollback' else 'Deploy'} {env}
    needs: {needs}{c}
    permissions:
      contents: read
      id-token: write
      attestations: read
    uses: {wf('backend-fun-deploy')}
    with:
      environment: {env}
      service-name: {E('inputs.service-name')}
      version: {version_expr}
      package-source: {source}
      change-type: {change}
      resource-group: {FUNC_RG(env)}
      test-suite: {E('inputs.test-suite')}
      platform-client-id: {CLIENT_ID}
      testing-ref: {TESTING_REF}
{secrets_block(sec)}"""


FN_IN = (COMMON_SVC_IN + APP_CONFIG_IN
         + inp('python-version', 'Runtime de Python (3.11 | 3.12 | 3.13).', req=False, default='3.12')
         + inp('test-suite', 'Carpetas de features Karate separadas por coma (vacío = service-name).', req=False, default='')
         + inp('openapi-path', 'Contrato OpenAPI a publicar en APIM (vacío = no se publica).', req=False, default='')
         + inp('api-path', 'Sufijo público en APIM.', req=False, default=''))


def fn_build_job(version_expr, cond=None, job='dev'):
    """Solo paquete: pruebas, Sonar y pip-audit ya corrieron en workflow-backend-fun-pr."""
    c = f'\n    if: {cond}' if cond else ''
    return f"""
  build:
    name: Build
    needs: validation{c}
    permissions:
      contents: read
      pull-requests: read
      id-token: write
      attestations: write
    uses: {wf('backend-fun-build')}
    with:
      version: {version_expr}
      runner: {R('build')}
      python-version: {E('inputs.python-version')}
      app-config: {E('inputs.app-config || github.event.repository.name')}
      config-environment: {CONFIG_ENV[job]}
      secrets-provider: {SECRETS_PROVIDER}
      platform-client-id: {CLIENT_ID}
{secrets_block(ARTIFACT + PLAT + VAULT(job) + AZ_NONPROD('AZURE_CLIENT_ID_CI'))}"""


fn_dev = header(f"{NAMES['fn']}-dev", FN_IN) \
    + validation_job('dev', 'backend-fun') \
    + fn_build_job(E('needs.validation.outputs.tag'), cond=APP_CHANGED) \
    + fn_deploy_job('deploy-dev', 'dev', '[validation, build]', E('needs.validation.outputs.tag'), 'artifact', 'AZURE_CLIENT_ID_DEV') \
    + api_publish_job('api-dev', 'dev', '[validation, deploy-dev]', E('needs.deploy-dev.outputs.url'), E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_DEV') \
    + regression_job('regression-dev', 'Regression dev', 'dev', '[validation, deploy-dev]', 'AZURE_CLIENT_ID_DEV', 'url', E('needs.deploy-dev.outputs.url'), function_app=True) \
    + CHERRY_PICK_JOB
emit(f"{OUT}/{NAMES['fn']}-dev.yml", fn_dev)

fn_rel_in = FN_IN + REL_EXTRA
fn_rel = header(f"{NAMES['fn']}-qa", fn_rel_in) \
    + validation_job('qa', 'backend-fun') \
    + fn_build_job(E('needs.validation.outputs.tag'), job='release') \
    + tag_rc_job('[validation, build]', 'function-package', 'assets') \
    + fn_deploy_job('deploy-qa', 'qa', '[validation, tag-rc]', E('needs.validation.outputs.tag'), 'artifact', 'AZURE_CLIENT_ID_QA') \
    + api_publish_job('api-qa', 'qa', '[validation, deploy-qa]', E('needs.deploy-qa.outputs.url'), E('needs.validation.outputs.tag'), 'AZURE_CLIENT_ID_QA') \
    + regression_job('regression-qa', 'Regression qa', 'qa', '[validation, deploy-qa]', 'AZURE_CLIENT_ID_QA', 'url', E('needs.deploy-qa.outputs.url'), function_app=True) \
    + perf_job('[validation, deploy-qa, regression-qa]', E('needs.deploy-qa.outputs.url')) \
    + dast_job('deploy-qa', E('needs.deploy-qa.outputs.url')) \
    + gates_job('[validation, deploy-qa, regression-qa, performance-qa, dast-qa]', ['regression-qa', 'performance-qa', 'dast-qa']) \
    + release_gate_job('assets')
fn_rel = with_analysis(fn_rel, fn_pr, 'tag-rc', 'tag-rc')
emit(f"{OUT}/{NAMES['fn']}-qa.yml", fn_rel)

fn_prod_in = PROD_COMMON_IN + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default='') \
    + inp('openapi-path', 'Contrato OpenAPI (vacío = sin APIM).', req=False, default='') + inp('api-path', 'Sufijo público en APIM.', req=False, default='')
fn_prod = header(f"{NAMES['fn']}-prod", fn_prod_in) + prod_validation('backend-fun', stack=False) \
    + approval_job('validation', f"prod {E('inputs.service-name')} {C('final-tag')}") + change_open_job('[validation, approval]') \
    + fn_deploy_job('deploy-prod', 'prod', '[validation, change-open]', E('needs.validation.outputs.final-tag'), 'release', None) \
    + api_publish_job('api-prod', 'prod', '[validation, deploy-prod]', E('needs.deploy-prod.outputs.url'), E('needs.validation.outputs.final-tag'), None) \
    + publish_job('assets', PUBLISH_NEEDS_BACKEND, PUBLISH_IF_BACKEND) + change_close_job(['deploy-prod'])
emit(f"{OUT}/{NAMES['fn']}-prod.yml", fn_prod)

fn_rb_in = (inp('environment', 'Ambiente a revertir (dev | qa | prod).') + inp('target-version', 'Tag liberado a redesplegar (vacío en prod = swap inmediato a la versión anterior).', req=False, default='')
            + inp('reason', 'Motivo del rollback (incidente / ticket).') + inp('service-name', 'Nombre del servicio: el nombre del repositorio (ej. ms-payments).')
            + inp('test-suite', 'Suite Karate (vacío = service-name).', req=False, default=''))
fn_rb = header(f"{NAMES['fn']}-rollback", fn_rb_in) + rollback_validation('backend-fun') + f"""
  resolve:
    name: Resolve mode
    needs: validation
    runs-on: {R('default')}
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
            [[ "$ENVIRONMENT" != "prod" || "$PRE" == "false" ]] || {{ echo "::error::$TARGET no tiene un Release publicado: su despliegue a prod nunca se verificó"; exit 1; }}
            SOURCE=release
          fi
          echo "source=$SOURCE" >> "$GITHUB_OUTPUT"
          echo "### Rollback $ENVIRONMENT: $SOURCE ${{TARGET:-swap}}" >> "$GITHUB_STEP_SUMMARY"
          printf '\\033[32m[OK]\\033[0m   %s\\n' "Rollback $ENVIRONMENT: origen $SOURCE ${{TARGET:-(slot de staging)}}"
""" + approval_job('[validation, resolve]', f"rollback {E('inputs.environment')} {E('inputs.service-name')} {E('inputs.target-version')}", E("inputs.environment == 'prod' && 'prod-approval' || ''")) \
    + fn_deploy_job('rollback', E('inputs.environment'), '[validation, resolve, approval]', E("inputs.target-version || 'swap'"), E('needs.resolve.outputs.source'), None, 'rollback').replace(
    f"""    secrets:
      AZURE_TENANT_ID""", f"""    secrets:
      AZURE_CLIENT_ID: {E("inputs.environment == 'qa' && secrets.AZURE_CLIENT_ID_QA || (inputs.environment == 'dev' && secrets.AZURE_CLIENT_ID_DEV || '')")}
      AZURE_SUBSCRIPTION_ID: {E("inputs.environment != 'prod' && secrets.AZURE_SUBSCRIPTION_ID_NONPROD || ''")}
      AZURE_TENANT_ID""")
emit(f"{OUT}/{NAMES['fn']}-rollback.yml", fn_rb)

NAMES['api'] = 'workflow-backend-api'
API_DIR_IN = inp('api-directory', 'Carpeta de la API: api.yml, contrato OpenAPI, policy.xml y operations/<operationId>.xml.', req=False, default='apim')
API_KEEP_IN = inp('keep-revisions', 'Revisiones anteriores de APIM que se conservan para rollback (1-50).', 'number', False, '10')
API_SMOKE_IN = inp('smoke', 'Smoke sin credenciales contra el gateway tras publicar (el runner debe alcanzar el gateway).', 'boolean', False, 'true')
API_KEEP_IN = API_KEEP_IN + API_SMOKE_IN
API_IN = COMMON_SVC_IN + API_DIR_IN + API_KEEP_IN
API_STACK = 'openapi'


def api_deploy_job(jid, env, needs, version_expr, client, ref='', change='deploy', cond=None):
    c = f'\n    if: {cond}' if cond else ''
    r = f"\n      ref: {ref}" if ref else ''
    ch = f"\n      change-type: {change}" if change != 'deploy' else ''
    sec = AZ_NONPROD(client) if client else [('AZURE_TENANT_ID', 'AZURE_TENANT_ID')]
    return f"""
  {jid}:
    name: {'Rollback' if change == 'rollback' else 'Publish'} {env}
    needs: {needs}{c}
    permissions:
      contents: read
      id-token: write
    uses: {wf('backend-api-deploy')}
    with:
      environment: {env}
      service-name: {E('inputs.service-name')}
      version: {version_expr}{r}{ch}
      api-directory: {E('inputs.api-directory')}
      apim-resource-group: {E('vars.APIM_RESOURCE_GROUP')}
      apim-name-prefix: {E('vars.APIM_NAME_PREFIX')}
      keep-revisions: {E('inputs.keep-revisions')}
      smoke: {E('inputs.smoke')}
      runner: {R('deploy')}
{secrets_block(sec)}"""


api_pr = header(f"{NAMES['api']}-pr", API_DIR_IN
                + inp('allow-breaking', 'Permitir breaking changes en el contrato (solo con versión MAJOR planificada).', 'boolean', False, 'false')
                + PR_COMMON_IN) \
    + validation_job('pr', 'backend-api', stack=API_STACK) + PR_LINT_JOB + f"""
  quality:
    name: Quality
    needs: [validation, pr-lint]
    if: {PR_ANALYSIS_IF}
    permissions:
      contents: read
    uses: {wf('quality-backend-api')}
    with:
      api-directory: {E('inputs.api-directory')}
      allow-breaking: {E('inputs.allow-breaking')}
      runner: {R('quality')}
""" + pr_gate_job(['validation', 'pr-lint', 'quality']).replace(
    f"          sonar-host-url: {E('vars.SONAR_HOST_URL')}\n          sonar-project-key: {C('sonar-project-key')}\n", '')
emit(f"{OUT}/{NAMES['api']}-pr.yml", api_pr)

api_dev = header(f"{NAMES['api']}-dev", API_IN) \
    + validation_job('dev', 'backend-api', stack=API_STACK) \
    + api_deploy_job('deploy-dev', 'dev', 'validation', C('tag'), 'AZURE_CLIENT_ID_DEV', cond=APP_CHANGED) \
    + CHERRY_PICK_JOB
emit(f"{OUT}/{NAMES['api']}-dev.yml", api_dev)

api_rel = header(f"{NAMES['api']}-qa", API_IN) \
    + validation_job('qa', 'backend-api', stack=API_STACK) \
    + tag_rc_job('validation') \
    + api_deploy_job('deploy-qa', 'qa', '[validation, tag-rc]', C('tag'), 'AZURE_CLIENT_ID_QA') \
    + release_gate_job('package', '[validation, deploy-qa]', None)
api_rel = with_analysis(api_rel, api_pr, 'tag-rc', 'tag-rc')
emit(f"{OUT}/{NAMES['api']}-qa.yml", api_rel)

api_prod = header(f"{NAMES['api']}-prod", PROD_COMMON_IN + API_DIR_IN + API_KEEP_IN) + prod_validation('backend-api', stack=False) \
    + approval_job('validation', f"prod {E('inputs.service-name')} {C('final-tag')}") + change_open_job('[validation, approval]') \
    + api_deploy_job('deploy-prod', 'prod', '[validation, change-open]', C('final-tag'), None, ref=C('final-tag')) \
    + publish_job('package', '[validation, deploy-prod]', "needs.deploy-prod.result == 'success'") + change_close_job(['deploy-prod'])
emit(f"{OUT}/{NAMES['api']}-prod.yml", api_prod)

api_rb_in = (inp('environment', 'Ambiente a revertir (dev | qa | prod).')
             + inp('target-version', 'Versión a volver a publicar (prod: vX.Y.Z liberada; qa: vX.Y.Z o rc; dev: también dev). Si su revisión sigue en APIM solo se marca como actual.')
             + inp('reason', 'Motivo del rollback (incidente / ticket).') + inp('service-name', 'Nombre del servicio: el nombre del repositorio (ej. ms-payments).')
             + API_DIR_IN + API_KEEP_IN)
api_rb = header(f"{NAMES['api']}-rollback", api_rb_in) + rollback_validation('backend-api') \
    + approval_job('validation', f"rollback {E('inputs.environment')} {E('inputs.service-name')} {E('inputs.target-version')}", E("inputs.environment == 'prod' && 'prod-approval' || ''")) \
    + api_deploy_job('rollback', E('inputs.environment'), '[validation, approval]', E('inputs.target-version'), None,
                     ref=E('inputs.target-version'), change='rollback').replace(
    f"""    secrets:
      AZURE_TENANT_ID""", f"""    secrets:
      AZURE_CLIENT_ID: {E("inputs.environment == 'qa' && secrets.AZURE_CLIENT_ID_QA || (inputs.environment == 'dev' && secrets.AZURE_CLIENT_ID_DEV || '')")}
      AZURE_SUBSCRIPTION_ID: {E("inputs.environment != 'prod' && secrets.AZURE_SUBSCRIPTION_ID_NONPROD || ''")}
      AZURE_TENANT_ID""")
emit(f"{OUT}/{NAMES['api']}-rollback.yml", api_rb)

SIGN_SECRETS = {'android': [],
                'ios': ['IOS_DIST_CERT_P12_BASE64', 'IOS_DIST_CERT_PASSWORD', 'IOS_APPSTORE_PROFILE_BASE64', 'IOS_ADHOC_PROFILE_BASE64']}
STORE_SECRETS = {'android': ['PLAY_SERVICE_ACCOUNT_JSON'],
                 'ios': ['APPSTORE_API_KEY_ID', 'APPSTORE_API_ISSUER_ID', 'APPSTORE_API_KEY_P8_BASE64']}
MOBILE_PLATFORMS = {'android': ['android'], 'ios': ['ios'], 'react-native': ['android', 'ios']}
BUNDLE = {'android': 'inputs.android-package', 'ios': 'inputs.ios-bundle-id'}
BUNDLE_BUILT = {'android': 'needs.build-android.outputs.bundle-id', 'ios': BUNDLE['ios']}
BUNDLE_HALT = {'android': 'inputs.android-package || needs.resolve.outputs.bundle-id', 'ios': BUNDLE['ios']}
DYNATRACE_APP = 'inputs.dynatrace-app-id || vars.DYNATRACE_APP_ID'
FIREBASE_APP = {p: f'inputs.firebase-app-id-{p} || vars.FIREBASE_APP_ID_{p.upper()}' for p in ('android', 'ios')}
ANDROID_PACKAGE_IN = inp('android-package', 'applicationId Android esperado. Vacío = el del APK compilado.', req=False, default='')
FIREBASE_IN = {p: inp(f'firebase-app-id-{p}', f'Firebase App ID {n}. Vacío = variable FIREBASE_APP_ID_{p.upper()} del repo.', req=False, default='')
               for p, n in (('android', 'Android'), ('ios', 'iOS'))}


MOBILE_CONFIG_IN = APP_CONFIG_IN
CONFIG_SECRETS = ['AZURE_CLIENT_ID', 'AZURE_TENANT_ID', 'AZURE_SUBSCRIPTION_ID']


MOBILE_SYMBOLS_IN = inp('dynatrace-app-id', 'Application ID de la app en Dynatrace. Vacío = variable DYNATRACE_APP_ID del repo; sin ninguna no sube símbolos.', req=False, default='') \
    + inp('crashlytics', 'false = no subir símbolos (mapping / dSYM) a Firebase Crashlytics. Vacío = se suben si la app incluye Crashlytics.', req=False, default='')


def mob_in(plats):
    s = COMMON_SVC_IN + MOBILE_CONFIG_IN + MOBILE_SYMBOLS_IN
    if 'android' in plats:
        s += ANDROID_PACKAGE_IN + FIREBASE_IN['android']
    if 'ios' in plats:
        s += inp('ios-bundle-id', 'Bundle identifier iOS.', req=False, default='') \
            + inp('apple-team-id', 'Apple Team ID.', req=False, default='') \
            + inp('ios-scheme', 'Scheme de Xcode.', req=False, default='App') \
            + FIREBASE_IN['ios']
    return s


def mobile_build_job(platform, framework, job, cond=None, symbols=True, needs='validation', ref='', chaos=False):
    c = f'\n    if: {cond}' if cond else ''
    ios = f"\n      apple-team-id: {E('inputs.apple-team-id')}\n      ios-scheme: {E('inputs.ios-scheme')}\n      macos-runner: {R('macos')}" if platform == 'ios' else ''
    crash = E(f"inputs.crashlytics != 'false' && ({FIREBASE_APP[platform]}) || ''") if symbols else '""'
    dt = E(DYNATRACE_APP) if symbols else '""'
    prod = f"\n      ref: {ref}" if ref else ''
    chaos_in = f"\n      chaos-build: {E('inputs.chaos-sdk')}" if chaos else ''
    task = BUILD_TASK if platform == 'android' else ''
    chaos_sec = [('CHAOS_SDK_KEY', 'CHAOS_SDK_KEY')] if chaos else []
    package = f'mobile-react-native-{platform}-package' if framework == 'react-native' else f'mobile-{platform}-package'
    return f"""
  build-{platform}:
    name: Build {platform}
    needs: {needs}{c}
    permissions:
      contents: read
      actions: read
      id-token: write
      attestations: write
    uses: {wf(package)}
    with:
      version-name: {E('needs.validation.outputs.version')}
      build-number: {E('needs.validation.outputs.build-number')}
      bundle-id: {E(BUNDLE[platform])}
      dynatrace-app-id: {dt}
      crashlytics-app-id: {crash}{ios}{prod}{task}{chaos_in}
      app-config: {E('inputs.app-config || github.event.repository.name')}
      config-environment: {CONFIG_ENV[job]}
      secrets-provider: {SECRETS_PROVIDER}
      platform-client-id: {CLIENT_ID}
{secrets_block([(s, s) for s in SIGN_SECRETS[platform]] + PLAT + VAULT(job) + [(s, s) for s in CONFIG_SECRETS] + ARTIFACT + chaos_sec)}"""


def mobile_distribute_job(platform, job, needs, build_expr="needs.validation.outputs.build-number", version_expr='needs.validation.outputs.version', binaries=True, firebase=True, extra='', symbols=False):
    fb = E(FIREBASE_APP[platform])
    b = f"\n      binaries-artifact: mobile-{platform}" if binaries else ''
    gcp = f"\n      gcp-wif-provider: {E('vars.GCP_WIF_PROVIDER')}\n      gcp-service-account: {E('vars.GCP_FIREBASE_SERVICE_ACCOUNT')}"
    fbl = (f"\n      firebase-app-id: {fb}" if firebase else '') + (gcp if firebase or symbols else '')
    if symbols:
        o = f'needs.build-{platform}.outputs'
        dt_expr = E(f"{o}.has-dynatrace == 'true' && ({DYNATRACE_APP}) || ''")
        cr_expr = E(f"{o}.has-crashlytics == 'true' && ({FIREBASE_APP[platform]}) || ''")
        fbl += (f"\n      symbols-artifact: symbols-{platform}"
                f"\n      dynatrace-app-id: {dt_expr}"
                f"\n      dynatrace-url: {E('vars.DYNATRACE_URL')}"
                f"\n      crashlytics-app-id: {cr_expr}")
        if platform == 'ios':
            fbl += (f"\n      macos-runner: {R('macos')}\n      app-name: {E('inputs.service-name')}"
                    f"\n      dss-client-url: {E('vars.DYNATRACE_DSSCLIENT_URL')}\n      dss-client-sha256: {E('vars.DYNATRACE_DSSCLIENT_SHA256')}")
    return f"""
  deploy-{platform}:
    name: Deploy {job} {platform}
    needs: {needs}
    permissions:
      contents: read
      id-token: write
      actions: read
    uses: {wf(f'mobile-{platform}-distribute')}
    with:
      workflow: {job}
      service-name: {E('inputs.service-name')}
      bundle-id: {E(BUNDLE_BUILT[platform])}
      version-name: {E(version_expr)}
      build-number: {E(build_expr)}{b}{fbl}{extra}
{secrets_block([(s, s) for s in STORE_SECRETS[platform]] + (KOBITON if job == 'qa' else []) + ([('DYNATRACE_API_TOKEN', 'DYNATRACE_API_TOKEN')] if symbols else []))}"""


KOBITON = [('KOBITON_USERNAME', 'KOBITON_USERNAME'), ('KOBITON_API_KEY', 'KOBITON_API_KEY')]
E2E_QA = [('E2E_QA_EMAIL', 'E2E_QA_EMAIL'), ('E2E_QA_PASSWORD', 'E2E_QA_PASSWORD')]
def chaos_artifact(platform):
    return "\n      chaos-artifact: " + E(f"needs.build-{platform}.outputs.has-chaos == 'true' && 'chaos-{platform}' || ''")


def kobiton_job(platform):
    return f"""
  e2e-{platform}:
    name: E2E {platform}
    needs: [validation, deploy-{platform}]
    permissions:
      contents: read
    uses: {wf(f'testing-mobile-{platform}')}
    with:
      kobiton-app: {E(f'needs.deploy-{platform}.outputs.kobiton-app')}
      suite: {E('inputs.kobiton-suite')}
      platform-client-id: {CLIENT_ID}
      testing-ref: {TESTING_REF}
{secrets_block(KOBITON + PLAT + E2E_QA)}"""


def mobile_chaos_job(platform):
    chaos_app = f"\n      kobiton-app-chaos: {E(f'needs.deploy-{platform}.outputs.kobiton-app-chaos')}"
    return f"""
  chaos-{platform}:
    name: Chaos {platform}
    needs: [validation, deploy-{platform}, e2e-{platform}]
    if: always() && needs.deploy-{platform}.result == 'success' && inputs.chaos-experiments != '[]' && inputs.chaos-experiments != ''
    permissions:
      contents: read
    uses: {wf('chaos-mobile')}
    with:
      platform: {platform}
      kobiton-app: {E(f'needs.deploy-{platform}.outputs.kobiton-app')}
      experiments: {E('inputs.chaos-experiments')}{chaos_app}
      blocking: {E('inputs.chaos-blocking')}
      platform-client-id: {CLIENT_ID}
      chaos-ref: {CHAOS_REF}
      testing-ref: {TESTING_REF}
{secrets_block(KOBITON + PLAT + [('CHAOS_SDK_KEY', 'CHAOS_SDK_KEY')])}"""


def halt_job(platform, multi):
    """Rollback móvil: un job por plataforma (uses no puede ser dinámico); en react-native solo corre el de inputs.platform."""
    cond = f"\n    if: inputs.platform == '{platform}'" if multi else ''
    build = f"\n      build-number: {E('needs.resolve.outputs.build-number')}" if platform == 'android' else ''
    return f"""
  rollback-{platform}:
    name: Rollback {platform} (halt rollout)
    needs: {'[validation, resolve, approval]' if platform == 'android' else '[validation, approval]'}{cond}
    permissions:
      contents: read
      id-token: write
      actions: read
    uses: {wf(f'mobile-{platform}-distribute')}
    with:
      workflow: halt
      service-name: {E('inputs.service-name')}
      bundle-id: {E(BUNDLE_HALT[platform])}
      version-name: {E('inputs.version')}{build}
{secrets_block([(s, s) for s in STORE_SECRETS[platform]])}"""


def gen_mobile(stack):
    N, plats = NAMES[stack], MOBILE_PLATFORMS[stack]
    framework = 'react-native' if stack == 'react-native' else 'native'
    label = {'android': 'Android nativo', 'ios': 'iOS nativo', 'react-native': 'React Native (Android + iOS)'}[stack]
    has_android, has_ios = 'android' in plats, 'ios' in plats
    android_task_in = ANDROID_BUILD_TASK_IN if has_android else ''
    IN = mob_in(plats) + android_task_in

    ios_test = f"\n      ios-scheme: {E('inputs.ios-scheme')}\n      ios-sources: {E('inputs.ios-sources')}\n      ios-tests: {E('inputs.ios-tests')}\n      macos-runner: {R('macos')}" if stack == 'ios' else ''
    sec_with = f"      ios-scheme: {E('inputs.ios-scheme')}\n      macos-runner: {R('macos')}\n" if stack == 'ios' else ''
    pr_in = MOBILE_PR_TASK_IN[stack] + PR_COMMON_IN + (inp('ios-scheme', 'Scheme de Xcode con pruebas.', req=False, default='App')
                            + inp('ios-sources', 'Carpetas de código para Sonar, separadas por coma.', req=False, default='Sources')
                            + inp('ios-tests', 'Carpetas de pruebas para Sonar, separadas por coma.', req=False, default='Tests') if stack == 'ios' else '')
    pr = header(f'{N}-pr', pr_in) \
        + validation_job('pr', 'mobile', stack=stack) + PR_LINT_JOB + f"""
  quality:
    name: Quality
    needs: validation
    if: {APP_CHANGED}
    permissions:
      contents: read
      pull-requests: read
    uses: {wf(f'quality-mobile-{stack}')}
    with:{ios_test or BUILD_TASK}
      sonar-host-url: {E('vars.SONAR_HOST_URL')}
      sonar-project-key: {C('sonar-project-key')}
      platform-client-id: {CLIENT_ID}
{secrets_block(SONAR + PLAT + ARTIFACT)}""" + security_job(f'security-mobile-{stack}', sec_with, 'write' if stack == 'android' else 'read', artifacts=True) \
        + pr_gate_job(['validation', 'pr-lint', 'quality', 'security'])
    emit(f'{OUT}/{N}-pr.yml', pr_after_lint(pr))

    dev_in = IN.replace(MOBILE_SYMBOLS_IN, '')
    dev = header(f'{N}-dev', dev_in) \
        + validation_job('dev', 'mobile', stack=stack) \
        + ''.join(mobile_build_job(p, framework, 'dev', APP_CHANGED, symbols=False) for p in plats) \
        + ''.join(mobile_distribute_job(p, 'dev', f'[validation, build-{p}]') for p in plats) \
        + CHERRY_PICK_JOB
    emit(f'{OUT}/{N}-dev.yml', dev)

    feat_env = E('inputs.environment')
    feat_in = inp('environment', 'Destino del build de la rama feat/feature/fix: dev | qa (Firebase App Distribution en Android, TestFlight en iOS).') + dev_in.replace(FIREBASE_IN['ios'], '')
    feat_jobs = ''
    for p in plats:
        b = mobile_build_job(p, framework, 'dev', symbols=False)
        b = b.replace('config-environment: desarrollo', 'config-environment: ' + E("inputs.environment == 'qa' && 'calidad' || 'desarrollo'"))
        for s in ('VAULT_ROLE_ID', 'VAULT_SECRET_ID'):
            old = f"{s}: {E(vault_secret('DEV', s))}"
            assert old in b, s
            b = b.replace(old, f"{s}: " + E(vault_secret("inputs.environment == 'qa' && 'QA' || 'DEV'", s)))
        only = 'firebase' if p == 'android' else 'testflight'
        d = mobile_distribute_job(p, 'dev', f'[validation, build-{p}]', firebase=(p == 'android'), extra=f'\n      only: {only}')
        d = d.replace(f'    name: Deploy dev {p}', f"    name: {'Firebase' if p == 'android' else 'TestFlight'} {feat_env} {p}")
        d = d.replace('      workflow: dev\n', f'      workflow: {feat_env}\n')
        if p == 'android':
            d = d.replace('    secrets:\n      PLAY_SERVICE_ACCOUNT_JSON: ' + E('secrets.PLAY_SERVICE_ACCOUNT_JSON') + '\n', '')
        feat_jobs += b + d
    feat = header(f'{N}-feat', feat_in) \
        + validation_job('feat', 'mobile', stack=stack, extra=f'      environment: {feat_env}\n') + feat_jobs
    emit(f'{OUT}/{N}-feat.yml', feat)

    rel_in = IN + inp('kobiton-suite', 'Suite E2E en platform-testing-automation/mobile.') \
        + inp('chaos-experiments', 'Lista JSON de experimentos de platform-chaos-engineering/mobile-experiments (vacío = sin chaos).', req=False, default='[]') \
        + inp('chaos-blocking', 'true = un experimento de chaos en Fail o Error bloquea los gates de qa. false = solo informa.', req=False, default='false') \
        + (inp('chaos-sdk', 'Compilar el build chaos (mobile-chaos-sdk) y subirlo a Kobiton para los experimentos whitebox: true | false. No bloquea el release.', req=False, default='false') if framework == 'native' else '')
    builds = ', '.join(f'build-{p}' for p in plats)
    gate_needs = ', '.join(['validation', 'tag-rc'] + [f'deploy-{p}' for p in plats] + [f'e2e-{p}' for p in plats] + [f'chaos-{p}' for p in plats])
    rel = header(f'{N}-qa', rel_in) \
        + validation_job('qa', 'mobile', stack=stack) \
        + ''.join(mobile_build_job(p, framework, 'release', chaos=(framework == 'native')) for p in plats) \
        + f"""
  tag-rc:
    name: Tag RC
    needs: [validation, {builds}]
    permissions:
      contents: read
      actions: read
    uses: {wf('platform-release-rc')}
    with:
      tag: {E('needs.validation.outputs.tag')}
      assets-artifact: mobile-*
      platform-client-id: {CLIENT_ID}
{secrets_block(PLAT)}""" + ''.join(mobile_distribute_job(p, 'qa', f'[validation, build-{p}, tag-rc]', symbols=True, extra=chaos_artifact(p) if framework == 'native' else '') for p in plats) \
        + ''.join(kobiton_job(p) for p in plats) + ''.join(mobile_chaos_job(p) for p in plats) + f"""
  gates:
    name: QA gates
    if: always() && needs.tag-rc.result == 'success'
    needs: [{gate_needs}]
    runs-on: {R('default')}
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
          if echo "$NEEDS" | jq -e 'to_entries | all(.value.result == "success" or ((.key | startswith("chaos-")) and .value.result == "skipped"))' >/dev/null; then P=true; else P=false; fi
          echo "$NEEDS" | jq -r 'to_entries[] | "Gate \\(.key): \\(.value.result)"' | while IFS= read -r l; do printf '\\033[36m[INFO]\\033[0m %s\\n' "$l"; done
          echo "passed=$P" >> "$GITHUB_OUTPUT"
          [[ "$P" != "true" ]] || printf '\\033[32m[OK]\\033[0m   %s\\n' "Gates de qa aprobados"
          [[ "$P" == "true" ]] || {{ echo "::error::Gates de qa no aprobados"; exit 1; }}
""" + release_gate_job('assets')
    rel = with_analysis(rel, pr, 'tag-rc', 'tag-rc')
    emit(f'{OUT}/{N}-qa.yml', rel)

    prod_in = PROD_COMMON_IN + MOBILE_CONFIG_IN + MOBILE_SYMBOLS_IN + android_task_in \
        + (ANDROID_PACKAGE_IN + FIREBASE_IN['android']
           + inp('play-rollout', 'Fracción inicial del rollout en Google Play (0.01-1.0).', req=False, default='0.1') if has_android else '') \
        + (inp('ios-bundle-id', 'Bundle identifier iOS.', req=False, default='') + inp('apple-team-id', 'Apple Team ID (prod compila el IPA).', req=False, default='')
           + inp('ios-scheme', 'Scheme de Xcode.', req=False, default='App')
           + FIREBASE_IN['ios'] if has_ios else '')
    prod_jobs = ', '.join(f'deploy-{p}' for p in plats)
    publish_if = PUBLISH_IF_MOBILE if len(plats) > 1 else f"needs.deploy-{plats[0]}.result == 'success'"
    builds = ', '.join(f'build-{p}' for p in plats)
    prod = header(f'{N}-prod', prod_in) + prod_validation('mobile', stack=stack) \
        + ''.join(mobile_build_job(p, framework, 'prod', needs='validation',
                                   ref=E('needs.validation.outputs.final-tag')) for p in plats) \
        + approval_job(f'[validation, {builds}]', f"prod {E('inputs.service-name')} {C('final-tag')}") + change_open_job('[validation, approval]') \
        + ''.join(mobile_distribute_job(p, 'prod', f'[validation, change-open, build-{p}]', 'needs.validation.outputs.build-number',
                                        'needs.validation.outputs.version', True, False,
                                        extra=(f"\n      play-rollout: {E('inputs.play-rollout')}" if p == 'android' else ''), symbols=True)
                  for p in plats) \
        + publish_job('assets', f'[validation, {prod_jobs}]', publish_if, assets='mobile-*') \
        + change_close_job([f'deploy-{p}' for p in plats])
    emit(f'{OUT}/{N}-prod.yml', prod)

    multi = len(plats) > 1
    plat_expr = E('inputs.platform') if multi else plats[0]
    rb_in = (inp('platform', 'Plataforma (android | ios).') if multi else '') + inp('version', 'Versión en producción a detener (X.Y.Z).') \
        + inp('reason', 'Motivo (incidente / ticket).') + inp('service-name', 'Nombre de la app: el nombre del repositorio (ej. ms-payments).') \
        + (inp('android-package', 'applicationId Android. Vacío = el del APK adjunto al Release.', req=False, default='') if has_android else '') \
        + (inp('ios-bundle-id', 'Bundle identifier iOS.', req=False, default='') if has_ios else '')
    resolve_if = "\n    if: inputs.platform == 'android'" if multi else ''
    resolve = f"""
  resolve:
    name: Resolve prod build
    needs: validation{resolve_if}
    runs-on: {R('default')}
    timeout-minutes: 10
    permissions:
      contents: read
    outputs:
      build-number: {E('steps.r.outputs.build')}
      bundle-id: {E('steps.r.outputs.bundle-id')}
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
      - name: Android SDK
        uses: {act('domains/mobile/android/config/sdk-setup')}
        with:
          packages: build-tools;35.0.0
      - name: Read prod APK
        id: r
        env:
          GH_TOKEN: {E('steps.read-token.outputs.token')}
          VERSION: {E('inputs.version')}
          REPO: {E('github.repository')}
        run: |
          set -euo pipefail
          [[ "$VERSION" =~ ^[0-9]+\\.[0-9]+\\.[0-9]+$ ]] || {{ echo "::error::version debe ser X.Y.Z"; exit 1; }}
          github_api() {{ bash "$GITHUB_API_SH" "$@"; }}
          github_api release download "v$VERSION" --repo "$REPO" --pattern app-release.apk --dir bin
          github_api release download "v$VERSION" --repo "$REPO" --pattern SHA256SUMS-android --dir bin
          (cd bin && grep -E '[[:space:]]\\*?app-release\\.apk$' SHA256SUMS-android | sha256sum -c --quiet -) || {{ echo "::error::app-release.apk de v$VERSION no coincide con SHA256SUMS-android"; exit 1; }}
          AAPT2=$(find "$ANDROID_HOME/build-tools" -mindepth 2 -maxdepth 2 -name aapt2 -type f | sort -V | tail -1)
          [[ -x "$AAPT2" ]] || {{ echo "::error::No se encontró aapt2 en $ANDROID_HOME/build-tools"; exit 1; }}
          LINE=$("$AAPT2" dump badging bin/app-release.apk | head -1)
          PKG=$(sed -n "s/^package: name='\\([^']*\\)'.*/\\1/p" <<<"$LINE")
          BUILD=$(sed -n "s/.* versionCode='\\([0-9]*\\)'.*/\\1/p" <<<"$LINE")
          VN=$(sed -n "s/.* versionName='\\([^']*\\)'.*/\\1/p" <<<"$LINE")
          [[ "$PKG" =~ ^[a-z][a-z0-9_]*(\\.[a-z0-9_]+)+$ && "$BUILD" =~ ^[0-9]+$ ]] || {{ echo "::error::No se pudo leer applicationId / versionCode del APK"; exit 1; }}
          [[ "$VN" == "$VERSION" ]] || {{ echo "::error::El APK de v$VERSION tiene versionName $VN"; exit 1; }}
          {{ echo "build=$BUILD"; echo "bundle-id=$PKG"; }} >> "$GITHUB_OUTPUT"
          echo "### Halt android v$VERSION · $PKG · versionCode $BUILD" >> "$GITHUB_STEP_SUMMARY"
          printf '\\033[32m[OK]\\033[0m   %s\\n' "APK de prod v$VERSION · $PKG · versionCode $BUILD"
""" if has_android else ''
    rb = header(f'{N}-rollback', rb_in) \
        + rollback_validation('mobile', 'prod') + resolve \
        + approval_job('validation', f"halt {plat_expr} v{E('inputs.version')}") + ''.join(halt_job(p, multi) for p in plats)
    emit(f'{OUT}/{N}-rollback.yml', rb)


NAMES['lib'] = 'workflow-library'
LIB_TOOL_IN = (inp('working-directory', 'Directorio del proyecto (pom.xml, settings.gradle[.kts], package.json o project.yml / *.xcodeproj).', req=False, default='.')
               + inp('java-version', 'maven | gradle | android: versión LTS de Java (17 | 21 | 25; android: 17 | 21).', req=False, default='17')
               + inp('node-version', 'npm: versión LTS de Node.js (22 | 24).', req=False, default='24')
               + inp('ios-scheme', 'ios: scheme del framework; su nombre es el del módulo Swift, el XCFramework, el pod y el paquete SPM.', req=False, default=''))
LIB_IOS_PUBLISH_IN = inp('ios-deployment-target', 'ios: versión mínima de iOS para el podspec y Package.swift. Vacío = la del scheme.', req=False, default='')
LIB_IOS_PR_IN = (inp('ios-sources', 'ios: carpetas de código para Sonar, separadas por coma.', req=False, default='Sources')
                 + inp('ios-tests', 'ios: carpetas de pruebas para Sonar, separadas por coma.', req=False, default='Tests'))
LIB_IN = inp('service-name', 'Nombre de la librería: el nombre del repositorio (ej. ms-payments).') + LIB_TOOL_IN + LIB_IOS_PUBLISH_IN
def lib_tool_with(kind):
    return f"""      working-directory: {E('inputs.working-directory')}
      java-version: {E('inputs.java-version')}
      node-version: {E('inputs.node-version')}
      runner: {R(kind)}
      macos-runner: {R('macos')}
      ios-scheme: {E('inputs.ios-scheme')}
"""


def lib_build_job(job, needs, tag_expr, cond=None):
    c = f'\n    if: {cond}' if cond else ''
    return f"""
  build:
    name: Build
    needs: {needs}{c}
    permissions:
      contents: read
    uses: {wf('library-build')}
    with:
      workflow: {job}
      stack: {C('stack')}
      tag: {tag_expr}
      ios-deployment-target: {E('inputs.ios-deployment-target')}
{lib_tool_with('build')}{secrets_block(ARTIFACT)}"""


def lib_publish_job(jid, name, job, needs, tag_expr):
    return f"""
  {jid}:
    name: {name}
    needs: {needs}
    permissions:
      contents: read
      packages: write
      id-token: write
      attestations: write
    uses: {wf('library-publish')}
    with:
      workflow: {job}
      stack: {C('stack')}
      tag: {tag_expr}
      artifact: {E('needs.build.outputs.artifact')}
      runner: {R('deploy')}
      platform-client-id: {CLIENT_ID}
{secrets_block(ARTIFACT[:2] + PLAT)}"""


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
      stack: {C('stack')}{BUILD_TASK}
{lib_tool_with('quality')}      ios-sources: {E('inputs.ios-sources')}
      ios-tests: {E('inputs.ios-tests')}
      sonar-host-url: {E('vars.SONAR_HOST_URL')}
      sonar-project-key: {C('sonar-project-key')}
{secrets_block(SONAR + ARTIFACT)}"""

LIB_PR_IN = LIB_PR_TASK_IN + LIB_TOOL_IN + LIB_IOS_PR_IN + PR_COMMON_IN
lib_pr = header(f"{NAMES['lib']}-pr", LIB_PR_IN) \
    + validation_job('pr', 'library') + PR_LINT_JOB + LIB_QUALITY_JOB \
    + security_job('security-library', f"      stack: {C('stack')}\n      ios-scheme: {E('inputs.ios-scheme')}\n      macos-runner: {R('macos')}\n", artifacts=True) \
    + pr_gate_job(['validation', 'pr-lint', 'quality', 'security'])
emit(f"{OUT}/{NAMES['lib']}-pr.yml", pr_after_lint(lib_pr))

lib_dev = header(f"{NAMES['lib']}-dev", LIB_IN) \
    + validation_job('dev', 'library') \
    + lib_build_job('dev', 'validation', C('tag'), cond=APP_CHANGED) \
    + CHERRY_PICK_JOB
emit(f"{OUT}/{NAMES['lib']}-dev.yml", lib_dev)

lib_rel = header(f"{NAMES['lib']}-qa", LIB_IN) \
    + validation_job('qa', 'library') \
    + lib_build_job('qa', 'validation', C('tag')) \
    + lib_publish_job('publish-rc', 'Publish rc', 'qa', '[validation, build]', C('tag')) + f"""
  tag-rc:
    name: Tag RC
    needs: [validation, publish-rc]
    permissions:
      contents: read
      actions: read
    uses: {wf('platform-release-rc')}
    with:
      tag: {C('tag')}
      platform-client-id: {CLIENT_ID}
{secrets_block(PLAT)}""" + release_gate_job('package', '[validation, tag-rc]', None)
lib_rel = with_analysis(lib_rel, lib_pr, 'publish-rc', 'publish-rc')
emit(f"{OUT}/{NAMES['lib']}-qa.yml", lib_rel)

lib_prod_in = inp('release-tag', 'Versión certificada por QA a publicar (vX.Y.Z, creada por el sign-off de release). Vacío = el tag desde el que se ejecutó el workflow.', req=False, default='') \
    + inp('service-name', 'Nombre de la librería: el nombre del repositorio (ej. ms-payments).') \
    + inp('require-merged-to', 'Rama que debe contener el commit de la versión. Vacío = no validar.', req=False, default='') + LIB_TOOL_IN + LIB_IOS_PUBLISH_IN
lib_prod = header(f"{NAMES['lib']}-prod", lib_prod_in) \
    + prod_validation('library') \
    + lib_build_job('prod', 'validation', C('final-tag')) \
    + approval_job('[validation, build]', f"prod {E('inputs.service-name')} {C('final-tag')}") + change_open_job('[validation, approval]') \
    + lib_publish_job('publish-prod', 'Publish prod', 'prod', '[validation, build, change-open]', C('final-tag')) \
    + publish_job('package', '[validation, publish-prod]', "needs.publish-prod.result == 'success'") + change_close_job(['publish-prod'])
emit(f"{OUT}/{NAMES['lib']}-prod.yml", lib_prod)


for _stack in MOBILE_PLATFORMS:
    gen_mobile(_stack)
print('ok')

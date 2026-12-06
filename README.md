# platform-workflows

Toda la orquestación CI/CD vive aquí. Los repos de servicio solo tienen callers que invocan un **orquestador** con `secrets: inherit`; el orquestador resuelve la configuración en `shared-config.yml` y llama a los **workflows de dominio**, que usan `platform-actions`.

```
servicio/.github/workflows/{pr,dev,release,prod,rollback}.yml   (secrets: inherit)
   └─> pipeline-<familia>-<etapa>.yml                         orquestador
         ├─> shared-config.yml                                vars + secretos centralizados (secrets: inherit)
         └─> <dominio>-*.yml                                  secretos explícitos
               └─> cvch29/platform-actions/<dominio>/...@main
```

GitHub no admite subcarpetas en `.github/workflows`; el dominio va como prefijo (validado por `self-lint.yml`).

## Orquestadores

| Etapa | backend-ms (Java / Node / Go → AKS) | backend-fun (Python → Functions) | mobile (Android / iOS / RN) |
|---|---|---|---|
| PR | `pipeline-pr.yml` (único, `family` + `stack`) | `pipeline-pr.yml` | `pipeline-pr.yml` |
| dev | `pipeline-ms-dev.yml` | `pipeline-fn-dev.yml` | `pipeline-mobile-dev.yml` |
| release / qa | `pipeline-ms-release.yml` | `pipeline-fn-release.yml` | `pipeline-mobile-release.yml` |
| prod | `pipeline-ms-prod.yml` | `pipeline-fn-prod.yml` | `pipeline-mobile-prod.yml` |
| rollback | `pipeline-ms-rollback.yml` | `pipeline-fn-rollback.yml` | `pipeline-mobile-rollback.yml` |

TBD: `release.yml` llama al orquestador de release con `promote-to-prod: true`, que anida el de prod tras los gates (aprobación del environment `prod`). GitFlow: `prod.yml` manual con el tag rc, valida que esté integrado en `main` y que `release.yml` pasó, y abre el back-merge a `develop`.

### `shared-config.yml`

Único lugar que lee `vars.*` y comprueba secretos. Recibe `family` (`ms | fn | mobile | pr`) y `service-name`; publica como outputs Sonar, Nexus (Maven, npm, GOPROXY, PyPI; vacío si no hay credenciales), ACR, AKS y resource groups por ambiente, Functions, APIM, Firebase/WIF, runner macOS, `port-enabled` y las refs inmutables de `platform-charts`, `platform-testing-automation` y `platform-chaos-engineering`. Si falta un secreto requerido por la familia, falla antes de gastar minutos de build. Cambiar Sonar o Nexus para toda la organización = cambiar una variable de org (o el default aquí y publicar tag).

### PR: qué corre según lo que cambia

| Cambio | gobierno | secretos | lint CI | build + tests + Sonar, CodeQL, SCA, IaC, imagen / mobsfscan, contrato OpenAPI |
|---|:-:|:-:|:-:|:-:|
| Solo `.github/`, `renovate.json`, `.commitlintrc` | ✓ | ✓ | ✓ | — |
| Solo documentación | ✓ | ✓ | — | — |
| Código, manifiestos, `CHANGELOG.md` | ✓ | ✓ | si también tocó `.github/` | ✓ |
| Nocturno (`schedule`) o manual (`workflow_dispatch`) | — | ✓ historial completo | ✓ | ✓ |

El job `gate` (`PR / PR gate`) es el único check requerido: agrega los resultados y acepta `skipped` solo cuando el cambio no aplicaba.

### Dónde se verifica el código

Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks corren **solo en `pipeline-pr`**: en cada PR, cada noche sobre la rama por defecto (`schedule` en el `pr.yml` del servicio, escalonado por repo) y a demanda (`workflow_dispatch`, cualquier rama). Los pipelines `dev` y `release` de las tres familias ya no las repiten: solo empaquetan lo verificado — backend-ms con `backend-ms-build.yml` `mode: package` (+ IaC/Kyverno y Trivy, firma y SBOM de la imagen), backend-fun con `backend-fun-build.yml` `mode: package` (solo el zip) y mobile directo con `mobile-package.yml` (binarios firmados).

Esto se sostiene con dos condiciones:

- **PR al día con la rama base** (`strict` en el ruleset / branch protection): lo que se fusiona es exactamente lo que se probó. Sin esto, dos PRs verdes fusionados seguidos producen código que nadie probó.
- **Corrida nocturna**: da a SonarQube y a CodeQL la línea base de la rama (sin ella el PR no distingue código nuevo de existente), detecta CVEs publicados después del merge y revisa el historial completo de secretos.

Los fixes a `release/*` o `hotfix/*` entran por PR, así que también pasan por este pipeline.

## Workflows de dominio

| Dominio | Workflow | Responsabilidad |
|---|---|---|
| shared | `shared-config.yml` · `shared-version.yml` | Configuración central · versión dev/rc/final + build number |
| quality | `quality-governance.yml` · `quality-workflow-lint.yml` | Título, ramas, commits · linters de `.github/` |
| security | `security-code.yml` | CodeQL por stack (build-mode según lenguaje), Dependency Review, Trivy SCA, mobsfscan |
| | `security-secrets.yml` · `security-iac.yml` · `security-dast.yml` | gitleaks (commits del PR / historial completo de noche) · Helm + Kyverno + Hadolint + Trivy config · ZAP |
| backend-ms | `backend-ms-build.yml` | `stack: java | nodejs | golang` · `mode: verify` (build + tests + Sonar, en PR) · `mode: package` (solo artifact runtime, en dev/release) |
| backend-fun | `backend-fun-build.yml` · `backend-fun-deploy.yml` | `mode: verify` (ruff + pytest + pip-audit + Sonar, en PR) · `mode: package` (zip Run-From-Package, en dev/release) · deploy por ambiente, slot staging + smoke + swap en prod |
| backend-api | `backend-api-contract.yml` · `backend-api-publish.yml` | Spectral + oasdiff · import en APIM |
| mobile | `mobile-test.yml` · `mobile-package.yml` · `mobile-distribute.yml` | Tests + Sonar (solo en PR) · binarios firmados + `build-info.json` · Firebase / Play / App Store (`dev | qa | prod | halt`) |
| testing | `testing-regression.yml` · `testing-performance.yml` · `testing-mobile.yml` | Karate · k6-operator · Kobiton |
| chaos | `chaos-litmus.yml` | Experimentos Litmus en serie (solo AKS) |
| platform | `platform-container.yml` · `platform-release.yml` · `platform-deploy.yml` | Imagen runtime + Trivy + SBOM + firma · tag rc/final (imagen o assets) · GitOps + Argo + smoke |

## Port

`port/`: blueprints `service` (familia, stack, estrategia), `release` (rc → liberado, gates, tipo de artefacto) y `deployment` (ambiente, runtime `aks | azure-functions | android | ios`, deploy/rollback, build number), scorecard `release-readiness` y mapeo de la integración GitHub por prefijo de repo y topics.

## Reglas

- `permissions: contents: read` a nivel de workflow; cada job amplía solo lo necesario.
- `secrets: inherit` solo en caller → orquestador y orquestador → `shared-config`; los workflows de dominio reciben secretos explícitos. Los de producción son secrets del environment `prod` del servicio.
- Referencias internas por tag inmutable (workflows `@main`, actions `@main`); terceros por SHA.
- Los orquestadores se generan con un script y se validan con actionlint, yamllint y zizmor en `self-lint.yml`.

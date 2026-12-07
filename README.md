# platform-workflows

Toda la orquestación CI/CD vive aquí. Los repos de servicio solo tienen callers que invocan un **orquestador** con `secrets: inherit`; el orquestador arranca siempre con el job **`validation`** (`shared-validation.yml`) y luego llama a los **workflows de dominio**, que usan `platform-actions`.

```
servicio/.github/workflows/{pr,dev,release,prod,rollback}.yml   (secrets: inherit)
   └─> pipeline-<familia>-<etapa>.yml                         orquestador
         ├─> validation   shared-validation.yml               ejecutor · ambiente · runner · versión · vars + secretos (secrets: inherit)
         ├─> pr-lint      quality-pr-lint.yml                 solo PR: título, rama origen, plantilla, commits
         ├─> build        backend-ms-build.yml                build (+ test + Sonar en PR) → IaC por ambiente → imagen
         └─> <dominio>-*.yml                                  deploy, pruebas, release… (secretos explícitos)
               └─> cvch29/platform-actions/<dominio>/...@main
```

GitHub no admite subcarpetas en `.github/workflows`; el dominio va como prefijo (validado por `self-lint.yml`).

## Orquestadores

| Etapa | backend-ms (Java / Node / Go → AKS) | backend-fun (Python → Functions) | mobile (Android / iOS / RN) |
|---|---|---|---|
| PR | `pipeline-ms-pr.yml` | `pipeline-fn-pr.yml` | `pipeline-mobile-pr.yml` |
| dev | `pipeline-ms-dev.yml` | `pipeline-fn-dev.yml` | `pipeline-mobile-dev.yml` |
| release / qa | `pipeline-ms-release.yml` | `pipeline-fn-release.yml` | `pipeline-mobile-release.yml` |
| prod | `pipeline-ms-prod.yml` | `pipeline-fn-prod.yml` | `pipeline-mobile-prod.yml` |
| rollback | `pipeline-ms-rollback.yml` | `pipeline-fn-rollback.yml` | `pipeline-mobile-rollback.yml` |

TBD: `release.yml` llama al orquestador de release con `promote-to-prod: true`, que anida el de prod tras los gates (aprobación del environment `prod`). GitFlow: `prod.yml` manual con el tag rc, valida que esté integrado en `main` y que `release.yml` pasó, y abre el back-merge a `develop`.

### Forma de todo pipeline

| Etapa | Jobs |
|---|---|
| PR / nocturno / manual | `validation` → `pr-lint` (solo `pull_request`) · `build` / `fn-build` / `mobile-build` · `security-code` · `api-contract` → `gate` |
| dev | `validation` → `build` (ms: runtime + IaC `dev` + imagen publicada · fn: zip · mobile: `build-android` / `build-ios`) → deploy dev → … |
| release | `validation` → `build` (ms: IaC `qa prod`) → tag rc → deploy qa → pruebas → gates → [TBD] prod |
| prod | `validation` (incluye release readiness) → release final → deploy prod → back-merge (sin build: se promueve el rc) |
| rollback | `validation` → resolve (versión destino) → rollback (sin build) |

### `validation` (`shared-validation.yml`)

Un solo job, el único que lee `vars.*` y comprueba secretos. Recibe `stage` (`pr | dev | release | prod | rollback`), `family` (`ms | fn | mobile | pr`), `stack`, `branching-strategy`, `service-name` y, según la etapa, `environment`/`reason` (rollback) o `rc-tag`/`require-merged-to`/`gates-workflow` (prod).

| Paso | Qué valida / resuelve |
|---|---|
| Contexto | Evento y rama por etapa y estrategia (TBD `main` · GitFlow `develop`; `release/*`, `hotfix/*`), stack válido para la familia → **ambiente** (`dev`, `qa`, `prod` o el del rollback), etiqueta `pr-N \| nightly-N \| manual-N`, versión esperada y hotfix |
| Configuración | Sonar, Nexus (vacío sin credenciales), ACR, AKS y Functions **del ambiente destino** (y de los tres), APIM, Firebase, **runner** (`RUNNER_LINUX`, `MACOS_RUNNER`), Port, refs de repos de plataforma; falla si falta un secreto requerido por la familia |
| Ejecutor | `shared/actor-validate`: push → permiso write/maintain/admin; `workflow_dispatch`, prod y rollback → miembro del squad dueño (`squad-<tribu>-<squad>` desde custom properties o topics) o de `PLATFORM_ADMIN_TEAM`; bots solo de `PIPELINE_TRUSTED_BOTS` y nunca en prod/rollback; `schedule` = sistema |
| Environments | Existe el GitHub Environment destino (release: `qa` y `release`) |
| Cambios | PR y dev: app / CI / docs (`changed-files`); dev sin cambios de app no construye |
| Versión | dev `vX.Y.Z-dev.N` · release `vX.Y.Z-rc.N` (versión de la rama) · prod: rc (input o tag) + **release readiness** → `vX.Y.Z` |
| PR | gitleaks (commits del PR; historial completo de noche/manual) · linters de `.github/` si cambió (también en dev) |

Cambiar Sonar o Nexus para toda la organización = cambiar una variable de org (o el default aquí).

### PR: qué corre según lo que cambia

| Cambio | `pr-lint` | `validation`: gitleaks | `validation`: lint CI | `build` (+ IaC e imagen en ms), CodeQL, SCA / mobsfscan, contrato OpenAPI |
|---|:-:|:-:|:-:|:-:|
| Solo `.github/`, `renovate.json`, `.commitlintrc` | ✓ | ✓ | ✓ | — |
| Solo documentación | ✓ | ✓ | — | — |
| Código, manifiestos, `CHANGELOG.md` | ✓ | ✓ | si también tocó `.github/` | ✓ |
| Nocturno (`schedule`) o manual (`workflow_dispatch`) | — | ✓ historial completo | ✓ | ✓ |

El job `gate` (`PR / PR gate`) es el único check requerido: exige `validation` en verde y acepta `skipped` en el resto solo cuando el cambio no aplicaba.

### Dónde se verifica el código

Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks corren **solo en `pipeline-<familia>-pr`** (uno por familia, para que cada servicio vea solo los jobs de su tecnología): en cada PR, cada noche sobre la rama por defecto (`schedule` en el `pr.yml` del servicio, escalonado por repo) y a demanda (`workflow_dispatch`, cualquier rama). Los pipelines `dev` y `release` de las tres familias ya no las repiten: solo empaquetan lo verificado — backend-ms con `backend-ms-build.yml` `mode: package` (un solo job: runtime → Helm por ambiente + Kyverno + Hadolint → imagen con Trivy, firma y SBOM), backend-fun con `backend-fun-build.yml` `mode: package` (solo el zip) y mobile directo con `mobile-package.yml` (binarios firmados).

Esto se sostiene con dos condiciones:

- **PR al día con la rama base** (`strict` en el ruleset / branch protection): lo que se fusiona es exactamente lo que se probó. Sin esto, dos PRs verdes fusionados seguidos producen código que nadie probó.
- **Corrida nocturna**: da a SonarQube y a CodeQL la línea base de la rama (sin ella el PR no distingue código nuevo de existente), detecta CVEs publicados después del merge y revisa el historial completo de secretos.

Los fixes a `release/*` o `hotfix/*` entran por PR, así que también pasan por este pipeline.

## Workflows de dominio

| Dominio | Workflow | Responsabilidad |
|---|---|---|
| shared | `shared-validation.yml` | Job `validation`: contexto, configuración, ejecutor, environments, cambios, versión dev/rc/final + build number, readiness, gitleaks y lint de `.github/` |
| quality | `quality-pr-lint.yml` | Job `pr-lint`: título, rama origen → destino, plantilla, tamaño, CHANGELOG, commits firmados |
| security | `security-code.yml` | CodeQL por stack (build-mode según lenguaje), Dependency Review, Trivy SCA, mobsfscan |
| | `security-dast.yml` | ZAP |
| backend-ms | `backend-ms-build.yml` | Job `build` único · `stack: java \| nodejs \| golang` · build (`mode: verify`: + tests + Sonar, en PR) → Helm `values-<env>` + Kyverno + Hadolint + Trivy config → imagen runtime + Trivy (`publish`: push + SBOM + firma + Port, en dev/release) |
| backend-fun | `backend-fun-build.yml` · `backend-fun-deploy.yml` | `mode: verify` (ruff + pytest + pip-audit + Sonar, en PR) · `mode: package` (zip Run-From-Package, en dev/release) · deploy por ambiente, slot staging + smoke + swap en prod |
| backend-api | `backend-api-contract.yml` · `backend-api-publish.yml` | Spectral + oasdiff · import en APIM |
| mobile | `mobile-test.yml` · `mobile-package.yml` · `mobile-distribute.yml` | Tests + Sonar (solo en PR) · binarios firmados + `build-info.json` · Firebase / Play / App Store (`dev | qa | prod | halt`) |
| testing | `testing-regression.yml` · `testing-performance.yml` · `testing-mobile.yml` | Karate · k6-operator · Kobiton |
| chaos | `chaos-litmus.yml` | Experimentos Litmus en serie (solo AKS) |
| platform | `platform-release.yml` · `platform-deploy.yml` | Tag rc/final (imagen o assets) · GitOps + Argo + smoke |
| | `platform-tools-install.yml` · `platform-tools-terraform.yml` | Manual: instala / actualiza / desinstala herramientas (SonarQube, Nexus, k6-operator, Litmus…) en el AKS de un ambiente con Terraform · reutilizable por herramienta (chart `platform-charts/tools/<tool>`, state `platform-tools/<env>/<tool>.tfstate`) |

### Herramientas de plataforma con Terraform

**Actions → platform-tools-install → Run workflow**: `environment` (`tools | dev | qa | prod`), `tools` (ej. `sonarqube,nexus`), `command` (`plan` por defecto, `apply`, `destroy`). Una ejecución por herramienta, en serie, cada una con aprobación del environment **`platform-tools-<env>`**. Se niega si la herramienta está habilitada en Argo CD para ese clúster (ver `platform-charts/README.md`).

Configuración: variables `PLATFORM_APP_ID`, `TFSTATE_RESOURCE_GROUP`, `TFSTATE_STORAGE_ACCOUNT` (opcional `TFSTATE_CONTAINER`), `AKS_RESOURCE_GROUP_<ENV>` / `AKS_CLUSTER_NAME_<ENV>` (incluye `_TOOLS`, default `rg-aks-tools` / `aks-platform-tools`); secret `PLATFORM_APP_PRIVATE_KEY`; y en cada environment `platform-tools-<env>`: reviewers de plataforma y `AZURE_CLIENT_ID` / `AZURE_TENANT_ID` / `AZURE_SUBSCRIPTION_ID` de una identidad con federated credential `repo:<org>/platform-workflows:environment:platform-tools-<env>`, **Storage Blob Data Contributor** sobre el contenedor de state y **Azure Kubernetes Service RBAC Cluster Admin** (o equivalente) en el AKS.

## Port

`port/`: blueprints `service` (familia, stack, estrategia), `release` (rc → liberado, gates, tipo de artefacto) y `deployment` (ambiente, runtime `aks | azure-functions | android | ios`, deploy/rollback, build number), scorecard `release-readiness` y mapeo de la integración GitHub por prefijo de repo y topics.

## Reglas

- `permissions: contents: read` a nivel de workflow; cada job amplía solo lo necesario.
- `secrets: inherit` solo en caller → orquestador y orquestador → `shared-validation`; los workflows de dominio reciben secretos explícitos. Los de producción son secrets del environment `prod` del servicio.
- Referencias internas por tag inmutable (workflows `@main`, actions `@main`); terceros por SHA.
- Los orquestadores se generan con un script y se validan con actionlint, yamllint y zizmor en `self-lint.yml`.

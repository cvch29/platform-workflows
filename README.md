# platform-workflows

Toda la orquestación CI/CD vive aquí. Los repos de servicio solo tienen callers que invocan un **orquestador** con `secrets: inherit`; el orquestador arranca siempre con el job **`validation`** (`shared-validation.yml`) y luego llama a los **workflows de dominio**, que usan `platform-actions`.

```
servicio/.github/workflows/workflow-{pr,dev,qa,prod,rollback[,feat]}.yml   (secrets: inherit)
   └─> workflow-<familia>-<etapa>.yml                         orquestador
         ├─> validation   shared-validation.yml               ejecutor · ambiente · runner · versión · vars + secretos (secrets: inherit)
         ├─> pr-lint      quality-pr-lint.yml                 solo PR: título, rama origen, plantilla, commits
         ├─> quality      quality-backend-ms.yml              build + test + Sonar
         ├─> deploy-config deploy-config-backend-ms.yml       solo PR (AKS/OCP): Helm values dev/qa/prod
         ├─> build        backend-ms-{aks|ocp}-build.yml      dev/release: runtime → IaC por ambiente → imagen
         └─> <dominio>-*.yml                                  deploy, pruebas, release… (secretos explícitos)
               └─> cvch29/platform-actions/<dominio>/...@main
```

GitHub no admite subcarpetas en `.github/workflows`; el dominio va como prefijo (validado por `self-lint.yml`).

**Autoservicio (`workflows-self-service-*.yml`).** Aquí vive la lógica de las operaciones de `platform-selfservice`: una por operación, más `workflows-self-service-shared-config.yml`. En `platform-selfservice` solo quedan los callers con el mismo nombre sin prefijo (`github-repo-create.yml` → `workflows-self-service-github-repo-create.yml`), que conservan disparadores, `run-name` y `concurrency`, y pasan los secretos de forma explícita. `vars`, environments y checkout se resuelven en el repo que llama. Los inputs `choice` del caller llegan como `string`: los valores permitidos se fijan en el caller. Toda operación usa `self-service/authorize` y tiene `requested-by` (lo comprueba `self-lint`), salvo `github-repo-vars`: aplica a demanda lo que ya se aprobó por PR en `vars/`, y `apply` solo corre desde `main`.

## Orquestadores

Nombre: `workflow-<dominio>-<etapa>.yml`, etapa = `pr | dev | qa | prod | rollback` y, solo en mobile, `feat` (47 orquestadores; library tiene pr, dev, qa y prod, sin rollback). `workflow-mobile-<stack>-feat` compila una rama `feat/*`, `feature/*` o `fix/*` a pedido (destino `dev` o `qa`) y publica solo en Firebase App Distribution (Android) o TestFlight (iOS):

| Orquestador | Stacks | Destino | Seguridad (PR) |
|---|---|---|---|
| `workflow-backend-ms-aks-*` | java · nodejs · golang (custom property `cp_technology`) | AKS (Helm + Argo) | `security-backend-ms` |
| `workflow-backend-ms-ocp-*` | java · nodejs · golang (custom property `cp_technology`) | OpenShift · **esqueleto**: el deploy (`backend-ms-ocp-deploy`) falla con un aviso hasta definirlo | `security-backend-ms` |
| `workflow-backend-ms-appservice-*` | java · nodejs · golang (custom property `cp_technology`) | Azure App Service (Web App for Containers `app-<servicio>-<env>`, imagen de ACR; prod: slot `staging` + swap) | `security-backend-ms` |
| `workflow-backend-fun-*` | python | Azure Functions | `security-backend-fun` |
| `workflow-backend-api-*` | OpenAPI (stack fijo `openapi`) | Azure API Management (ver *APIs en APIM*) | sin CodeQL: el PR valida `api.yml`, políticas, Spectral y oasdiff |
| `workflow-mobile-android-*` | Android nativo (stack fijo) | Play + Firebase | `security-mobile-android` (CodeQL compilando con Gradle) |
| `workflow-mobile-ios-*` | iOS nativo (stack fijo) | App Store + Firebase | `security-mobile-ios` (runner macOS) |
| `workflow-mobile-react-native-*` | React Native (Android + iOS) | Play + App Store + Firebase | `security-mobile-react-native` (JS/TS + Android nativo con Gradle) |
| `workflow-library-{pr,dev,qa,prod}` | maven · gradle · npm · android · ios (custom property `cp_technology`) · **solo TBD** | maven · gradle · npm · android: GitHub Packages o Nexus (`vars.ARTIFACT_PUBLISH`) · ios: registro de artefactos (ver *Librerías móviles*). Jobs `build` (empaqueta una vez y deja el paquete como artefacto del run) y `publish-*` (sube esos mismos bytes): dev solo `build` (`X.Y.Z-dev.N`, no publica) · qa `build` → publica rc `X.Y.Z-rc.N` · prod `build` → aprobación `prod-approval` → publica `X.Y.Z` | `security-library` |

Los mobile ya no reciben `stack` ni `platform` (rollback): van fijos en cada orquestador; react-native mantiene `platform` en rollback. `play-rollout` solo existe donde hay Android.

**Trunk-Based Development en todas las familias (incluidas librerías). GitFlow ya no se soporta:**

```
workflow-qa.yml  release/X.Y.Z → análisis (quality · security) → rc vX.Y.Z-rc.N → qa → pruebas → gates ─┐
                                        └→ Security gates (hallazgos SAST/SCA → security-approval, security-glb) ─┤
             → Release gate: QA sign-off (release-approval, QA; acepta el Quality Gate de Sonar) → tag vX.Y.Z + Release pre-release   = versión certificada
workflow-prod.yml     manual, release-tag vX.Y.Z (o "Use workflow from" = el tag) → readiness → build → aprobación (prod-approval) → prod → Release Latest
```

- El tag final **solo** lo crea el sign-off de QA con la App de plataforma, después de los gates; prod solo despliega esos tags (`release-readiness` exige el Release en pre-release creado por la App).
- Una versión certificada no admite más rc: un arreglo posterior es `X.Y.(Z+1)` (`version-resolve` falla si `vX.Y.Z` ya existe).
- `require-merged-to` (opcional) exige que el commit de la versión esté en esa rama. En TBD un hotfix vive en `release/X.Y.Z`, así que no conviene exigir `main`.
- Los `workflow-prod.yml` usan `run-name: prod <versión>`: `fleet-approve.sh` (platform-selfservice) identifica así la versión de cada run.

### Forma de todo pipeline

| Etapa | Jobs |
|---|---|
| PR / nocturno / manual | `validation` → `pr-lint` (solo `pull_request`) · `quality` (ms) / `build` (fn, mobile) · `security` (`security-<familia>`) · `api-contract` (ms) → `gate` |
| dev | `validation` → `build` (ms: runtime + IaC `dev` + imagen publicada · fn: zip · mobile: `build-android` / `build-ios`) → deploy dev → … |
| release | `validation` → `build` (ms: IaC `qa prod`) → tag rc → deploy qa → pruebas → gates → **Release gate** (aprobación de seguridad si SAST/SCA dejaron hallazgos · sign-off de QA en `release-approval` → tag `vX.Y.Z` + Release pre-release) |
| prod | `validation` (release readiness de `vX.Y.Z`) → `approval` (environment `prod-approval`, la única aprobación) → deploy prod (despliegue + smoke; library: publicación del paquete) → publicar Release (Latest). Microservicios (AKS y OCP): `build` del tag `vX.Y.Z` con la imagen en el ACR de prod antes de abrir el cambio y desplegar. Functions: sin build, se despliega el zip del rc certificado. Móvil: compila el tag |
| rollback | `validation` → resolve (versión destino) → rollback (sin build) |

### `validation` (`shared-validation.yml`)

Un solo job, el único que lee `vars.*` y comprueba secretos. Recibe `workflow` (`pr | dev | qa | prod | rollback | feat`; `qa` es el release candidate; `feat` solo mobile, por `workflow_dispatch` desde `feat/*`, `feature/*` o `fix/*`), el `dominio` que atiende el orquestador (`backend-ms | backend-fun | backend-api | mobile | library`), `service-name` (obligatorio en todos los orquestadores: lo envía el caller con el nombre del repo; los jobs lo usan directo desde `inputs.service-name`) y, según la etapa, `environment`/`reason` (rollback), `environment` (feat: `dev | qa`) o `release-tag`/`require-merged-to` (prod).

| Paso | Qué valida / resuelve |
|---|---|
| Custom properties | Primer paso, en todos los jobs: `shared/repo-properties` lee las custom properties del repo, las muestra en el summary y las expone como outputs (`properties` en JSON, `vertical`, `grupo`, `technology`, `dominio`). El dominio sale del prefijo del nombre del repo (`ms-`/`mic-`/`ncd-mic-` → `backend-ms`, `fun-`/`fn-` → `backend-fun`, `api-` → `backend-api`, `app-` → `mobile`, `lib-` → `library`) y debe coincidir con el orquestador llamado; `cp_technology` debe ser válida para ese dominio y los jobs la reciben como `needs.validation.outputs.stack`. La estrategia de ramas es siempre TBD: ya no existe la propiedad `branching` |
| Contexto | Evento y rama por etapa (`main` en dev; `release/X.Y.Z` en qa), stack válido para el dominio → **ambiente** (`dev`, `qa`, `prod` o el del rollback), etiqueta `pr-N \| nightly-N \| manual-N`, versión esperada y hotfix (`release/X.Y.Z` con Z mayor que 0) |
| Configuración | Un step común y uno por dominio, que corre solo si el dominio del repo lo necesita (ver *Configuración por dominio*). Los secretos faltantes se avisan con un warning, por ahora no bloqueante |
| Extensiones YAML | Todos los dominios y etapas: falla si hay archivos `*.yaml` en `helm/`, `api/`, `apim/` o `e2e/`, con el archivo y el nombre `.yml` que debe tener. Plataforma solo lee `.yml` ahí (`helm/values-<env>.yml`, `api/openapi.yml`, `apim/api.yml`, `e2e/e2e.yml`): un `.yaml` se ignoraría sin avisar |
| Perfil del servicio | Backend (`backend-ms`, `backend-fun`): `shared/service-profile` detecta el framework desde el repo (Spring Boot, Quarkus, o la convención de Node.js y Go), lee `application.properties` o `.yml` y publica `openapi-path` y `openapi-file` como outputs del workflow, que usa `security-dast`. Las rutas de readiness y liveness no salen de aquí: las define el chart (`health.readiness`, `health.liveness` en los values) y los jobs las leen del workload desplegado (`deploy-checks`, smoke, caos) o de la Web App (health check en App Service) |
| Ejecutor | `shared/actor-validate`: push → permiso write/maintain/admin; `workflow_dispatch`, prod y rollback → miembro de un equipo de la vertical dueña (`<vertical>-dev`, `-dev-lt` o `-qa`, desde la custom property `cp_vertical`), de `PLATFORM_OPERATOR_TEAM` (`operator-glb`) o de `PLATFORM_ADMIN_TEAM` (`devsecops-glb`); bots solo de `PIPELINE_TRUSTED_BOTS` o el de la App de pipelines (cherry-pick directo, merges automáticos), y nunca en prod/rollback; `schedule` = sistema |
| Environments | Existe el GitHub Environment destino (release: `qa`, `release-approval` y, si hay excepción de seguridad, `security-approval`; prod: `prod` y `prod-approval`) |
| Cambios | PR y dev: app / CI / docs (`changed-files`); dev sin cambios de app no construye |
| Versión | dev `vX.Y.Z-dev.N` (X.Y.Z = la del CHANGELOG o, si ya se liberó, la siguiente según los commits desde su tag, igual que release-cut; N = número de run de `workflow-dev.yml`) · release `vX.Y.Z-rc.N` (versión de la rama `release/X.Y.Z` o `release/vX.Y.Z`; el pipeline agrega la `v` a los tags) · prod: `vX.Y.Z` (input `release-tag` o el tag del run) + **release readiness** (tag y Release pre-release de la App, rc de origen y, si se pide, integrado en `require-merged-to`) → `final-tag`, `rc-tag` |
| PR | gitleaks (commits del PR; historial completo de noche/manual) · linters de `.github/` si cambió (también en dev) |

#### Configuración por dominio

La configuración del job `validation` está separada en steps: uno común y uno por dominio. Cada step específico tiene solo las variables y secretos de su dominio y se salta en los demás, así el log de un repo muestra solo lo que le aplica. El dominio es el de `steps.props.outputs.dominio`, que sale del prefijo del nombre del repo y que el step `Check domain and stack` ya validó contra el orquestador.

| Step | Corre en | Variables y secretos | Outputs |
|---|---|---|---|
| `Check secrets and vars` (`cfg`) | Todos | Valida `service-name` · comprueba `GH_TOKEN` y, según `SECRETS_PROVIDER`, Vault (`VAULT_URL`, `*_VAULT_ROLE_ID`, `*_VAULT_SECRET_ID`) o Azure OIDC (`AZURE_TENANT_ID` y, en `backend-*`, `AZURE_SUBSCRIPTION_ID_NONPROD`, `AZURE_CLIENT_ID_CI` salvo `backend-api`, `AZURE_CLIENT_ID_DEV`, `AZURE_CLIENT_ID_QA`) | `sonar-project-key` |

En un dominio que no usa un valor, su output queda vacío.

Para agregar una variable de un dominio, se agrega en el `env:` de su step y en el bloque `outputs` del job apuntando a ese step (`steps.cfg-<dominio>.outputs.<nombre>`). Una variable que usan varios dominios va en el step común. Las que solo usa un job reutilizable no pasan por `validation`: el orquestador las pasa directo desde `vars` y las valida el job que las usa. Así van `AKS_RESOURCE_GROUP_<ENV>` y `AKS_CLUSTER_NAME_<ENV>` (`aks-connect`), `ACR_LOGIN_SERVER` y `ACR_LOGIN_SERVER_PROD` (build y deploy de backend-ms; en prod, la de prod si existe), `FUNC_RESOURCE_GROUP_<ENV>` (`backend-fun-deploy`), `APIM_RESOURCE_GROUP` y `APIM_NAME_PREFIX` (deploy y publicación de backend-api), `DYNATRACE_URL`, `DYNATRACE_DSSCLIENT_URL`, `DYNATRACE_DSSCLIENT_SHA256`, `DYNATRACE_APP_ID`, `FIREBASE_APP_ID_<ANDROID|IOS>`, `GCP_WIF_PROVIDER` y `GCP_FIREBASE_SERVICE_ACCOUNT` (distribución móvil), `PLATFORM_APP_CLIENT_ID` (Client ID de la GitHub App de plataforma), `PLATFORM_CHARTS_REF`, `PLATFORM_TESTING_REF` y `PLATFORM_CHAOS_REF` (ref de platform-testing-automation y platform-chaos-engineering, `main` si no existen) y `SONAR_HOST_URL` con el secreto `SONAR_TOKEN` (los valida `sonar-scan`; la clave del proyecto es `<org>_<nombre del repositorio>`, la calcula `validation` (output `sonar-project-key`) y no depende de `service-name`). Los valores de ejemplo del golden path (`aks-default-*`, `rg-aks-default-*`, `rg-func-default-*`) se rechazan.

Cambiar Sonar o el registro de artefactos (`ARTIFACT_*`) para toda la organización = cambiar una variable de org.

### PR: qué corre según lo que cambia

| Cambio | `pr-lint` | `validation`: gitleaks | `validation`: lint CI | `build` (+ IaC e imagen en ms), CodeQL, SCA / mobsfscan, contrato OpenAPI |
|---|:-:|:-:|:-:|:-:|
| Solo `.github/`, `.commitlintrc` | ✓ | ✓ | ✓ | — |
| Solo documentación | ✓ | ✓ | — | — |
| Código, manifiestos, `CHANGELOG.md` | ✓ | ✓ | si también tocó `.github/` | ✓ |
| Nocturno (`schedule`) o manual (`workflow_dispatch`) | — | ✓ historial completo | ✓ | ✓ |

El job `gate` (`PR / PR gate`, action `quality/pr-gate`) es el único check requerido: exige `validation` en verde y acepta `skipped` en el resto solo cuando el cambio no aplicaba. Su resumen detalla cada job (resultado, duración, enlace, pasos que fallaron o avisaron, motivo si se omitió), el Quality Gate de SonarQube con enlace al análisis y qué revisar, y se publica también como comentario del PR (uno solo, actualizado en cada run). Necesita `actions: read` y `pull-requests: write`, que ya dan los `workflow-pr.yml` de los repos. Los `quality-*.yml` exponen `sonar-quality-gate`, `sonar-dashboard-url` y `sonar-summary` (condiciones y métricas que se muestran en el comentario) para el gate.

### Dónde se verifica el código

Pruebas unitarias, SonarQube, CodeQL/SCA y gitleaks corren **solo en `workflow-<familia>-pr`** (uno por familia, para que cada servicio vea solo los jobs de su tecnología): en cada PR, cada noche sobre la rama por defecto (`schedule` en el `workflow-pr.yml` del servicio, escalonado por repo) y a demanda (`workflow_dispatch`, cualquier rama). Los pipelines `dev` y `release` de las tres familias ya no las repiten: solo empaquetan lo verificado — backend-ms con `backend-ms-{aks|ocp}-build.yml` (un solo job: runtime → Helm por ambiente + Kyverno + Hadolint → imagen con Trivy, firma y SBOM), backend-fun con `backend-fun-build.yml` (solo el zip), mobile con `mobile-<plataforma>-package.yml` (binarios firmados) y library con `library-publish.yml`. Todos los `workflow-<familia>-pr` tienen el mismo grafo: `validation` → `pr-lint` → `quality` (`quality-<familia>`) · `security` → `PR gate`. `quality` y `security` esperan a `pr-lint`: si el título, el ticket, los commits o la checklist de la descripción fallan, el análisis no arranca hasta corregirlos. En un PR borrador, las secciones de la descripción y la checklist obligatoria solo avisan, para que el análisis corra mientras se trabaja; se exigen al pasar a *Ready for review* (ese evento relanza el pipeline). Fuera de un PR (nocturno o manual) `pr-lint` se omite y el análisis corre igual.

Esto se sostiene con dos condiciones:

- **PR al día con la rama base** (`strict` en el ruleset / branch protection): lo que se fusiona es exactamente lo que se probó. Sin esto, dos PRs verdes fusionados seguidos producen código que nadie probó.
- **Corrida nocturna**: da a SonarQube y a CodeQL la línea base de la rama (sin ella el PR no distingue código nuevo de existente), detecta CVEs publicados después del merge y revisa el historial completo de secretos.

Los fixes a `release/*` o `hotfix/*` entran por PR, así que también pasan por este pipeline.

Cada familia publica sus pruebas con `test-report` y sube el artifact `test-results-<intento>` (backend-ms, backend-fun, mobile y library; iOS exporta JUnit desde el `.xcresult`). Con ese historial `flaky-tests` detecta pruebas intermitentes en el reporte de ingeniería de la flota.

### Provenance de artefactos

Con la variable `ARTIFACT_ATTESTATION = true` (organización o repo), `backend-fun-build`, `mobile-*-package` y `library-publish` (lo que empaquetó `library-build`) firman la provenance SLSA de lo que producen (`artifact-attest`). En prod, `backend-fun-deploy` verifica con `artifact-verify` que el zip del rc que se promueve tenga provenance de un workflow de plataforma antes de desplegarlo. Las imágenes ya se verifican con `image-verify` (firma + SBOM). Móvil y librerías compilan en prod, así que su provenance queda atestada en ese mismo job. Las attestations en repos privados requieren GitHub Enterprise Cloud y usan la instancia de Sigstore de GitHub, que `artifact-verify` todavía no valida.

## Tasks de las apps

Cada app envía en su workflow el task que quiere ejecutar y `platform-actions/shared/build-task` lo permite o rechaza antes de compilar, según `allowlist.yml` (ambiente, vertical y repo). Sin task se usa el estándar.

| Stack | PR (`build-task`) | dev, release y prod (`build-task`) |
|---|---|---|
| android | `:app:lintDebug :app:testDebugUnitTest :app:jacocoTestReport :app:assembleDebug` | `:app:bundleRelease :app:assembleRelease` |
| react-native | `typecheck lint test:ci` | el de android; iOS usa `ios-scheme` |
| ios | `ios-scheme: App`, se valida como `test -scheme App` | `ios-scheme: App`, se valida como `archive -scheme App` |
| java | `clean verify` | `clean verify` (la plataforma omite las pruebas) |
| nodejs | `lint test:ci build` | `build` |
| golang | `test ./...` | `build ./cmd/server` |
| python | `pytest` | No aplica: se empaqueta el código |
| librerías maven, gradle, npm | `clean verify`, `build`, `lint test:ci build` | No aplica: la publicación la fija la plataforma |

**`Check build task` solo revisa la allowlist.** En cada ambiente (PR, dev, release y prod) el task tiene que estar permitido para ese ambiente, la vertical y el repo; no se compara con el task del rc ni se guarda en ningún archivo. Mantener el mismo task en release y prod queda a cargo del equipo y de la allowlist: si DevSecOps solo permite un task de build por ambiente, release y prod compilan igual. Functions no compila en prod y las librerías publican siempre con el task de la plataforma.

**Cambios en la lista:** el PR de `platform-actions` la valida en el check `Allowlist de build-task` de `ci-lint`: claves, formato que acepta cada stack, reglas repetidas y que todo task de `calidad` esté también en `produccion`. Ese check debe ser obligatorio en la rama `main`.

## Librerías móviles

`workflow-library-*` con `stack: maven`, `gradle` o `npm` publica en GitHub Packages o en Nexus según `vars.ARTIFACT_PUBLISH` (`github` por defecto \| `nexus`; con `nexus`: `ARTIFACT_PUBLISH_REPOSITORY` para maven y gradle, `ARTIFACT_NPM_PUBLISH_REPOSITORY` para npm). Las dependencias se resuelven siempre por el mirror (`ARTIFACT_PROVIDER=nexus`): para leer paquetes publicados en GitHub Packages, el grupo de Nexus incluye un proxy a GitHub Packages (ver *Mirror Nexus y GitHub Packages* en puesta en marcha).

`workflow-library-*` con `stack: android` publica como las demás librerías Maven (GitHub Packages o Nexus según `vars.ARTIFACT_PUBLISH`); con `stack: ios`, en el registro de artefactos (`vars.ARTIFACT_PROVIDER` `nexus` o `jfrog`). Mismo modelo de versiones: dev solo empaqueta `X.Y.Z-dev.N`, qa publica `X.Y.Z-rc.N` y prod `X.Y.Z` (con aprobación). El PR corre `quality-library` (pruebas, cobertura y Sonar con `domains/mobile/test`) y `security-library` (CodeQL de mobile y SCA); iOS usa el runner macOS.

| | Android (`stack: android`) | iOS (`stack: ios`) |
|---|---|---|
| Qué necesita el repo | Gradle con `maven-publish`: `android { publishing { singleVariant("release") } }` y una `MavenPublication` `from(components["release"])` con `groupId` y `artifactId`, **sin** `version` (la fija el pipeline con `-Pversion`) | `project.yml` (XcodeGen) o `.xcodeproj` / `.xcworkspace` con un target de framework cuyo scheme se llama como el módulo (`ios-scheme`), y pruebas en ese scheme |
| PR (build-task) | stack `android-library` del allowlist: por defecto `lintDebug testDebugUnitTest assembleRelease` | stack `ios-library`: `test -scheme <ios-scheme>` (cada scheme se agrega al allowlist para el repo) |
| Qué publica | Las `MavenPublication` del proyecto: `build` las publica en un repositorio Maven local y `publish` sube esos archivos a GitHub Packages o a `vars.ARTIFACT_PUBLISH_REPOSITORY` (Maven hosted) | XCFramework (iphoneos + simulador, `BUILD_LIBRARY_FOR_DISTRIBUTION`) como `<módulo>/<versión>/<módulo>.xcframework.zip` en `vars.ARTIFACT_RAW_REPOSITORY` (raw hosted) |
| Distribución | Coordenadas Maven en el grupo de lectura (`ARTIFACT_REPOSITORY`); lo publicado en GitHub Packages se descarga directo de GitHub con `GH_PACKAGES_TOKEN` | **CocoaPods**: `Specs/<módulo>/<versión>/<módulo>.podspec.json` en `IOS_SPECS_REPOSITORY` (fuente `http` + `sha256`). **SPM**: `Package.swift` con `binaryTarget(url, checksum)` y tag `<versión>` en `<repo>-spm`, **solo si el registro es https** (SPM no acepta http; con http se omite con un warning) |
| Idempotencia | Si todas las publicaciones ya están en el registro no se vuelve a subir; si está solo una parte, falla | Si el zip ya existe se usa el publicado y su checksum; el podspec y el tag se crean una vez y no se reemplazan |

Requisitos de plataforma: en Nexus, un repo maven2 hosted para `ARTIFACT_PUBLISH_REPOSITORY` (las versiones `-rc.N` son releases: no requieren snapshots) y un repo raw hosted para `ARTIFACT_RAW_REPOSITORY`, con un usuario de CI con escritura en ambos. En GitHub, el repo `platform-ios-specs` (y `<repo>-spm` por librería cuando el registro tenga https) con la App de plataforma instalada; la App escribe con commits firmados.

Consumo: Android agrega el grupo del registro como repositorio Maven (en CI lo hacen `setup-artifact-registry` y `setup-github-packages`). CocoaPods: `source 'https://github.com/<org>/platform-ios-specs.git'` en el Podfile y credenciales del registro en `~/.netrc`. SPM: `.package(url: "https://github.com/<org>/<repo>-spm.git", from: "X.Y.Z")` y `~/.netrc` para el registro.

## APIs en APIM

`workflow-backend-api-*` es para repos que solo definen una API en Azure API Management: el equipo es dueño del contrato y de sus políticas, y plataforma gestiona con Terraform la instancia (`apim-<APIM_NAME_PREFIX>-<ambiente>` en `APIM_RESOURCE_GROUP`), los productos, los named values (referencias a Key Vault) y la política global. Ni Terraform gestiona APIs ni este pipeline toca productos, named values o la política global.

```
apim/
├── api.yml
├── openapi.yml
├── policy.xml
└── operations/createOrder.xml
```

El contrato es OpenAPI 3.0 o 3.1 con `operationId` en cada operación. `policy.xml` es opcional (sin él aplica la base de plataforma de `apim-api`) y `operations/<operationId>.xml` agrega la política de una operación.

`apim/api.yml` (`path` es el sufijo público, `products` deben existir, `subscriptionRequired` es opcional y por defecto `true`, `spec` es opcional y relativo a la carpeta; los backends son https, o http solo para un Service `*.svc.cluster.local`):

```yaml
name: orders
displayName: Orders API
description: Pedidos de clientes
path: orders
spec: openapi.yml
products: [internal]
subscriptionRequired: true
backends:
  dev: http://ms-orders.orders.svc.cluster.local:8080
  qa: https://orders.qa.mi-dominio.internal
  prod: https://orders.mi-dominio.internal
```

| Etapa | Qué hace |
|---|---|
| pr | `quality-backend-api`: `apim-api validate` (claves de `api.yml`, URLs, OpenAPI 3 con `operationId` únicos, cada política con `<base />` en `inbound`, `backend`, `outbound` y `on-error`, y cada `operations/*.xml` con su operación), Spectral (`openapi-lint`) y breaking changes contra la rama base (`allow-breaking: true` solo con versión MAJOR) |
| dev | push a `main` con cambios en `apim/` → publica `vX.Y.Z-dev.N` en APIM de dev |
| qa | rama `release/X.Y.Z` → tag `vX.Y.Z-rc.N` → publica en qa → sign-off de QA (`release-approval`) → tag `vX.Y.Z` |
| prod | `workflow_dispatch` con `release-tag` → readiness → aprobación `prod-approval` → cambio Ivanti → publica desde el tag certificado → Release *Latest* |
| rollback | `environment` + `target-version` + `reason` (prod con `prod-approval`): si la revisión de esa versión sigue en APIM solo la marca como actual; si no, la vuelve a publicar desde su tag |

Cada publicación crea una **revisión** nueva de la API con el contrato, el backend del ambiente y las políticas, la vincula a sus productos (no quita los que sobren: avisa), la marca como actual (release de APIM) y conserva solo las últimas `keep-revisions` (10 por defecto). La descripción de la revisión es la versión: si ya es la actual no se hace nada, así el job se puede reintentar.

Después de publicar, `backend-api-deploy` corre un **smoke** sin credenciales contra el gateway (input `smoke`, activo por defecto): llama a las operaciones GET sin parámetros de ruta y falla con 404 (la ruta no quedó publicada) o 5xx; si la API exige suscripción espera 401. En qa es el gate antes del sign-off. Si el runner no alcanza el gateway, desactívalo con `smoke: false` en el caller. La regresión funcional (Karate) y el DAST no aplican por ahora: Karate está desactivado en todas las familias y ZAP escanearía el gateway compartido completo.

Requisitos: la instancia y los productos de `api.yml` en cada ambiente; los named values que usen las políticas (la base de plataforma usa `{{tenant-id}}` y `{{api-audience}}`); environments `dev`, `qa`, `release-approval`, `prod` y `prod-approval`; y una identidad con **API Management Service Contributor** sobre la instancia: `AZURE_CLIENT_ID_DEV` y `AZURE_CLIENT_ID_QA` (secretos de organización, con `AZURE_SUBSCRIPTION_ID_NONPROD`) y `AZURE_CLIENT_ID` / `AZURE_SUBSCRIPTION_ID` en el environment `prod`. El runner de deploy (`RUNNER_DEPLOY*`) debe llegar a `management.azure.com`; el gateway puede ser interno.

## Workflows de dominio

| Dominio | Workflow | Responsabilidad |
|---|---|---|
| shared | `shared-validation.yml` | Job `validation`: contexto, configuración, ejecutor, environments, cambios, versión dev/rc/final + build number, readiness, gitleaks y lint de `.github/` |
| | `shared-cherry-pick.yml` | TBD: cherry-pick de un fix de `main` a `release/X.Y.Z`. Lo llama el job `cherry-pick` de `workflow-*-dev` (automático) |
| | `shared-release-cut.yml` | TBD: crea `release/X.Y.Z`, para un caller por repo. El camino estándar es `platform-selfservice` (`github-repo-release-cut`) |
| quality | `quality-pr-lint.yml` | Job `pr-lint`: título, rama origen → destino, plantilla, tamaño, CHANGELOG, commits firmados |
| | `quality-backend-ms.yml` | PR / nocturno / manual de backend-ms: job `quality` (build + pruebas + cobertura + SonarQube Quality Gate + linters de `quality/code-lint`: Hadolint y Checkstyle (java) o golangci-lint (golang); en nodejs el `npm run lint` del build; `stack: java \| nodejs \| golang`; si el repo tiene `e2e/e2e.yml`, corre además `testing-automation/e2e-mocks` con un token de la App de solo lectura para los contratos remotos; hoy ese step está comentado). No publica nada |
| | `deploy-config-backend-ms.yml` | Solo PR de backend-ms en AKS y OCP: job `deploy-config` (*Deploy config*), valida la configuración de despliegue; hoy el job `helm` (Helm `values-dev/qa/prod` contra platform-charts y los values GitOps). App Service no lo llama. En dev y release los values los valida el *Helm checks* del build |
| | `quality-backend-fun.yml` | PR / nocturno / manual de backend-fun: ruff + pytest + cobertura + pip-audit + Sonar |
| | `quality-mobile-android.yml` · `quality-mobile-ios.yml` · `quality-mobile-react-native.yml` | PR / nocturno / manual de mobile: Android Lint + JUnit + JaCoCo · xcodebuild test + xccov + SwiftLint (macOS) · tsc + eslint + jest + expo-doctor, y Sonar; con `e2e/e2e.yml`, también `testing-automation/e2e-mocks` (pruebas e2e de la app contra los contratos del backend; hoy ese step está comentado) |
| | `quality-library.yml` | PR / nocturno / manual de librerías: build + pruebas + cobertura + Sonar + lint (Checkstyle en maven, `npm run lint` en npm) (`stack: maven \| gradle \| npm`) |
| security | `security-backend-ms.yml` · `security-backend-fun.yml` | CodeQL del stack + Dependency Review + Trivy SCA. En backend-ms java, antes del Dependency Review envía el árbol completo de Maven (transitivas incluidas) al Dependency Graph con `advanced-security/maven-dependency-submission-action` y el secreto `GH_TOKEN`, sin pedir `contents: write` al caller |
| | `security-mobile-android.yml` · `security-mobile-ios.yml` · `security-mobile-react-native.yml` | CodeQL compilando el nativo (Gradle `gradle-task` / Xcode) + mobsfscan + SCA. Android: el árbol de dependencias de Gradle se envía al Dependency Graph (`gradle/actions/dependency-submission`) para que Dependency Review lo reconozca (el job `security` del orquestador y el `workflow-pr.yml` del repo necesitan `contents: write`) |
| | `security-library.yml` | CodeQL (maven: Maven · gradle: wrapper · npm: sin compilar) + Dependency Review + Trivy SCA |
| | CodeQL (todos) | Archivo de análisis de plataforma por dominio y tecnología (`platform-actions/security/codeql-config/<dominio>/<tecnología>/`): `workflow-pr.yml` en el PR y `analysis.yml` en el nocturno / manual |
| | `security-dast.yml` | DAST según `DAST_ENGINE` del repo: ZAP, Fortify ScanCentral DAST (espera el escaneo; resultados y política en SSC) o Fortify on Demand DAST Automated (asíncrono). Sin `DAST_ENGINE` no escanea. En qa escanea la URL `qa-base-url`. Con `target-mode: port-forward` (solo ZAP API scan; hoy ningún orquestador lo usa porque el DAST de dev está desactivado) hace port-forward al Service en el runner `SECURITY` (variables `RUNNER_SECURITY*`) y escanea `http://127.0.0.1` con el OpenAPI del servicio (ruta del perfil del servicio; si no lo publica, el archivo del repo). Inputs `zap-max-minutes` (20) y `zap-threads` (2) para el API scan |
| library | `library-build.yml` · `library-publish.yml` | **build** (sin environment, `contents: read`): fija la versión, empaqueta sin pruebas y sube el paquete como artefacto `library-<versión>` del run (maven: `deploy` a un repositorio local · gradle/android: `-Pversion` + init script con el repo `PlatformStage` · npm: `npm pack` · ios: XCFramework zip). `workflow: dev \| qa \| prod`; prod compila desde el tag certificado. **publish** (`workflow: qa \| prod` = environment, `packages: write`): descarga ese artefacto y sube los mismos bytes con `domains/library/publish` a GitHub Packages o Nexus (`vars.ARTIFACT_PUBLISH`; ios: raw + podspec/SPM). qa `X.Y.Z-rc.N` (npm dist-tag `rc`) · prod `X.Y.Z` (`latest`). Idempotente (versión ya publicada = no re-sube; publicada en parte = falla). npm en GitHub Packages: el `name` debe ser `@<owner>/…` |
| backend-ms | `backend-ms-aks-build.yml` · `backend-ms-ocp-build.yml` | Solo dev / release: job `build` único · `stack: java \| nodejs \| golang` · runtime (sin pruebas: ya corrieron en `quality-backend-ms`) → Helm `values-<env>` + Kyverno + Hadolint + Trivy config → imagen runtime + Trivy → push + SBOM + firma |
| | `backend-ms-appservice-deploy.yml` | App Service: usa el mismo `backend-ms-aks-build` con `helm-checks: false` (sin charts). Despliega la imagen en la Web App `app-<servicio>-<env>` del resource group `APPSERVICE_RESOURCE_GROUP_<DEV\|QA\|PROD>` (dev/qa directo; prod en el slot `staging`), espera la ruta de readiness, corre el smoke (Karate y colección Newman si existe) y en prod hace swap verificando `APP_VERSION`. Rollback: con `target-version` redespliega ese tag; en prod sin `target-version` hace swap inmediato con la versión anterior que quedó en `staging` |
| | `backend-ms-aks-deploy.yml` · `backend-ms-ocp-deploy.yml` | GitOps en AKS + Argo Rollouts + smoke (Karate y, si el repo tiene `collections/smoke.postman_collection.json`, la colección con Newman) · OCP: **esqueleto** que falla con aviso hasta definir el despliegue. El build OCP hoy publica en el mismo registry que AKS |
| backend-fun | `backend-fun-build.yml` · `backend-fun-deploy.yml` | Solo dev / release: zip Run-From-Package (pruebas y Sonar en `quality-backend-fun`) · deploy por ambiente, slot staging + smoke (Karate y la colección de Postman del repo con Newman, si existe) + swap en prod |
| backend-api | `quality-backend-api.yml` · `backend-api-deploy.yml` | Familia `workflow-backend-api-*`: valida la carpeta de la API (`domains/backend-api/apim-api`), Spectral y oasdiff · publica una revisión en APIM por ambiente (ver *APIs en APIM*) |
| | `backend-api-contract.yml` · `backend-api-publish.yml` | Para microservicios y Functions que publican su contrato al desplegar (hoy desactivado en el generador con `APIM_ENABLED` y `API_CONTRACT_ENABLED`) |
| mobile | `mobile-android-package.yml` · `mobile-ios-package.yml` | Binarios firmados + `SHA256SUMS-<plataforma>`, solo apps nativas. Android: el `applicationId` se lee del APK (salida `bundle-id`); input `build-task` con los tasks de Gradle que envía la app; `shared/build-task` lo permite o rechaza según `platform-actions/shared/build-task/allowlist.yml` (ambiente, vertical y repo). No genera archivos de metadatos: el rollback de Android lee `applicationId` y `versionCode` del `app-release.apk` adjunto al Release (verificado con `SHA256SUMS-android`, `aapt2 dump badging`) y el de iOS solo necesita la versión y el bundle id. Job `Build` (firma); input `ref` para que prod compile el tag certificado; con `dynatrace-app-id` o `crashlytics-app-id` deja el artifact `symbols-<plataforma>` y las salidas `has-dynatrace` / `has-crashlytics`. El tamaño de los binarios queda en el resumen (`app-size`). Android: el job falla si el AAB o el APK de release contienen `mobile-chaos-sdk`; con `chaos-build: true` compila además el build type `chaos` en el artifact `chaos-android` (sin bloquear el job), que el distribute de qa sube a Kobiton (`chaos-artifact` → `kobiton-app-chaos`). iOS: igual con los IPA de tienda y Ad Hoc; con `chaos-build: true` (solo nativo con XcodeGen) genera el proyecto con `CHAOS_SDK=true` (`project.chaos.yml`), archiva la configuración `Chaos` firmada Ad Hoc en `chaos-ios`. Los builds App Store, Ad Hoc y Chaos usan carpetas separadas (`build/<configuration>-<export-method>`) |
| mobile | `mobile-react-native-android-package.yml` · `mobile-react-native-ios-package.yml` | Lo mismo para React Native: `expo prebuild` genera el proyecto nativo y se compila desde `android/` o `ios/`, con registro npm además de Gradle o SwiftPM. Mismos artifacts y salidas que los nativos (`mobile-<plataforma>`, `symbols-<plataforma>`), por eso comparten `mobile-<plataforma>-distribute`. Sin build chaos; el job también falla si el release contiene `mobile-chaos-sdk` |
| | `mobile-android-distribute.yml` · `mobile-ios-distribute.yml` | Input `workflow` (`dev \| qa \| prod \| halt`) e input `only` (`firebase` en Android, `testflight` en iOS: solo ese destino, para los builds de feat; jobs `deploy-<plataforma>` y, en rollback, `rollback-<plataforma>`), un job por destino, sin job previo de validación: cada uno valida sus inputs y secretos en su primer step: `firebase` (dev/qa; APK obligatorio con `firebase-app-id-android`, IPA ad hoc si existe) · `kobiton` (solo qa, es decir `release/X.Y.Z`; APK / IPA ad hoc al App Repository, outputs `kobiton-app` = `kobiton-store:v<id>`, `kobiton-app-id`, `kobiton-version-id`) · `store` (qa: Play internal / TestFlight con el build del rc · prod: sube el AAB / IPA compilado en prod a Play production con rollout / App Store · halt). Con `symbols-artifact` (orquestador: release y prod) el job `firebase` también sube a Firebase Crashlytics los símbolos de `symbols-<plataforma>` cuando llega `crashlytics-app-id` (android: mapping + mapping file id del plugin de Gradle con `mappingFileUploadEnabled = false`, y `.so` nativas; ios: dSYM con `upload-symbols`, en el runner macOS); en prod solo corre esa parte y sin environment, para no pedir una segunda aprobación. El job `dynatrace` sube el mismo artifact a Dynatrace con `dynatrace-app-id` (android `mapping.txt` · ios dSYM en macOS) y `continue-on-error`. Ni el token de Dynatrace ni la identidad de GCP entran al build. Cada job recibe solo sus secretos y se reintenta por separado |
| testing | `testing-backend-ms-regression.yml` · `testing-backend-fun-regression.yml` | Karate @regression · ms: port-forward al Service en AKS · fun: URL de la Function + llave de función |
| | `testing-backend-ms-performance.yml` · `testing-backend-fun-performance.yml` | k6-operator en el AKS de qa · ms: Service interno · fun: URL de la Function. Input `environment` (`dev \| qa`, por defecto qa) en ms: elige los secretos y la configuración del ambiente. Temporal: el orquestador dev de ms AKS lo corre en dev (job `performance-dev`, perfil `smoke`, script `performance/<servicio>/load-test.js`) mientras no hay AKS de qa |
| | `testing-mobile-android.yml` · `testing-mobile-ios.yml` | E2E en Kobiton (Appium) sobre la versión que ya subió `mobile-<plataforma>-distribute` (input `kobiton-app`, no re-sube). Secretos opcionales `E2E_QA_EMAIL` / `E2E_QA_PASSWORD` (cuenta de prueba de la app; los pasa el release desde el repo u organización): sin ellos, las pruebas que necesitan sesión se omiten |
| chaos | `chaos-backend-ms.yml` | Experimentos Litmus en serie sobre el microservicio en el AKS de qa (solo backend-ms: Functions y apps móviles no corren como pods). Input `environment` (`dev \| qa`, por defecto qa). Temporal: el orquestador dev de ms AKS lo corre en dev (job `chaos-dev`, después de `performance-dev`) mientras no hay AKS de qa |
| | `chaos-mobile.yml` | Experimentos móviles YAML en serie (`platform-chaos-engineering/mobile-experiments`, validados por su Policy Engine) con la suite `chaos` de `platform-testing-automation/mobile`. Los blackbox corren sobre el `kobiton-app` del distribute de qa. Los whitebox corren sobre `kobiton-app-chaos` (build de testing con `mobile-chaos-sdk`), con la política firmada con el secret `CHAOS_SDK_KEY`; sin ese build quedan `Skipped`. Cada experimento deja su veredicto (`Pass`, `Fail`, `Skipped` o `Error`) y el job `report` arma la tabla del resumen; con `blocking: true` falla si alguno quedó en `Fail` o `Error`. El orquestador de release móvil lo llama por plataforma después del E2E solo si `chaos-experiments` no es `[]`, y entra en los gates: con `chaos-blocking: false` (por defecto) solo informa; con `true` un experimento fallido bloquea el release |
| platform | `platform-release-rc.yml` · `platform-security-gate.yml` · `platform-release-gate.yml` · `platform-release-publish.yml` | Tag rc (+ pre-release con assets) · **Release gate** (`QA sign-off` en `release-approval`, después de `Security gates`) · `platform-security-gate.yml`: resumen de hallazgos y, solo si SAST/SCA dejaron alguno, aprobación en `security-approval`: tag final `vX.Y.Z` + Release pre-release · publicación del Release final tras prod (Latest). |
| | `platform-change.yml` | Gestión de cambios de prod en **Ivanti** alrededor del deploy de todos los `workflow-*-prod`: job `change-open` (crea el cambio con las evidencias del pipeline; con `IVANTI_WAIT_APPROVAL=true` espera al CAB y, si lo rechaza, no se despliega) y `change-close` (resultado del deploy: éxito / fallo / cancelado; fallos y cancelaciones también a **Teams**). Sin `IVANTI_BASE_URL` no crea cambios. Antes, `deploy-freeze-check`: con una ventana vigente en `DEPLOY_FREEZE` no se despliega |
| | `security-scorecard.yml` | OpenSSF Scorecard del repo que llama (SARIF en Code scanning). Callers semanales en los repos de plataforma (`self-scorecard.yml` / `scorecard.yml`) |
| selfservice (reportes) | `workflows-self-service-platform-credentials-expiry.yml` · `workflows-self-service-github-ownership-report.yml` | Programados desde `platform-selfservice`: vencimientos de certificados / perfiles iOS, tokens de Sonar y Dynatrace y fechas de `CREDENTIALS_EXPIRY_DATES` (aviso por Teams) · inventario de propiedad y hallazgos del modelo de equipos. También `workflows-self-service-github-security-alerts-report`, `-github-access-review`, `-fleet-engineering-report` (DORA, despliegues por ambiente y pruebas intermitentes) y `-fleet-sbom-monitor` (CVE nuevos en prod) |
| | `platform-tools-bootstrap.yml` | Manual: instala Argo CD (`platform-charts/tools/argo-cd` en la revisión que fija `platform-charts/gitops/values-<env>.yaml`) y aplica las raíces `platform-tools-<env>` y `platform-apps-<env>`; aprobación del environment `platform-tools-<env>` |
| | `platform-tools-install.yml` · `platform-tools-terraform.yml` | Manual: instala / actualiza / desinstala herramientas (SonarQube, Nexus, k6-operator, Litmus…) en el AKS de un ambiente con Terraform · reutilizable por herramienta (chart `platform-charts/tools/<tool>`, state `platform-tools/<env>/<tool>.tfstate`) |
| infraestructura | `platform-infra-stack.yml` | Plan o apply de una unidad de Terragrunt en un ambiente, para `platform-infrastructure`: plan de solo lectura + políticas OPA + Checkov + costo → aprobación `infra-<env>` → apply solo si el plan no cambió |
| | `platform-terraform-ci.yml` · `platform-tag-release.yml` | CI de repos de Terraform (validate, tests, TFLint, Trivy, Checkov, Terragrunt, terraform-docs) · versión de un repo de plataforma: tag `vX.Y.Z` + Release |
| imágenes de runner | `platform-runner-image.yml` | Construye, prueba y escanea una imagen de `platform-runner-images`; con `publish`, la sube al ACR firmada y con SBOM |
| imágenes base | `platform-base-image.yml` | Construye, prueba y escanea una imagen de `platform-base-images` (imágenes base de las apps con la CA corporativa); con `publish`, la sube al ACR firmada y con SBOM |
| | `platform-terraform-test.yml` | Terratest en una suscripción de pruebas: despliega, comprueba y destruye |

### Variables y secretos de las apps (`env-vars/`, `secrets-hv/`, `secrets-kv/`)

La configuración de las apps vive versionada en este repo, con historial y revisión por PR:

| Carpeta | Contenido | Action |
|---|---|---|
| `env-vars/` | Variables no secretas: `defaults` + `environments.<desarrollo\|calidad\|produccion>` | `shared/load-vars` |
| `secrets-hv/` | Qué secretos leer de HashiCorp Vault (`vault.path`) y cómo exponerlos (`env`, `output` text / file, `quoted`, `decoding: base64`) | `shared/load-secrets-hv` |
| `secrets-kv/` | Lo mismo para Azure Key Vault: `keyvault.names.<ambiente>` (o `keyvault.name`) y claves con guiones (Key Vault no admite `_`). Key Vault no tiene rutas: `keyvault.prefix` hace de ruta y el secreto leído es `<prefix>--<key>`. Android, iOS y Firebase comparten `kv-ncd-mobile-<env>` con los prefijos `android`, `ios` y `firebase`; una app puede usar `android--<app>` en `apps/<app>.yml`. Backend: `backend-ms.yml` (prefijo `backend`) y `backend-fun.yml` (`functions`) en `kv-ncd-backend-<env>`, y `apps/<servicio>.yml` con el nombre del servicio como prefijo; `shared--…` para lo común a varios servicios. Son ejemplos de secretos del pipeline (build y pruebas): los de runtime de los microservicios van en `secrets` del chart, con `platform.keyVault.prefix`. Las claves no pueden tener `--` ni empezar o terminar en guion. `prefix` en un secreto reemplaza al del archivo (`""` = sin prefijo, para un secreto común) | `shared/load-secrets-kv` |

Los builds de mobile (`mobile-*-package`, nativos y React Native), microservicios (`backend-ms-{aks,ocp}-build`) y Functions (`backend-fun-build`) cargan esta configuración con `app-config` (por defecto, el nombre del repo): las variables con `shared/platform-config` y los secretos según la variable `SECRETS_PROVIDER` del repo o de la organización (por defecto `hv`; `hv` → `shared/platform-secrets-hv`, `kv` → `shared/platform-secrets-kv`, que avisa y sigue si falta un Key Vault o un secreto declarado (con la variable `KV_FAIL_ON_MISSING` = `true` en el repo o la organización, falla si falta un secreto), `none` → solo variables), cada uno con solo sus inputs. La configuración es el archivo base del tipo (`mobile-android`, `mobile-ios`, `backend-ms`, `backend-fun`) + `apps/<app>.yml`. Las variables (`env-vars/`) y los secretos (`secrets-hv/` y `secrets-kv/`) suman una capa intermedia si el repo (o su vertical en `github-repo-vars`) define la variable `CONFIG_FILE_ENV` (para `env-vars/`) o `CONFIG_FILE_SECRETS` (para `secrets-hv/` y `secrets-kv/`) con la ruta del archivo relativa a esa carpeta (ej. `backend-ms-tribu-canales-tradicionales-java.yml` o `apps/<app>.yml`); el job falla si el archivo no existe en la carpeta. Sin la variable no hay capa intermedia. El orden es tipo → archivo de la variable → app, y si un env se repite gana la capa más específica. Para leer de varios orígenes: en Key Vault cada capa puede declarar su `keyvault.names` (las siguientes lo heredan) y cada secreto su propio `keyvault` (`name` o `names.<ambiente>`); en HashiCorp Vault cada capa puede declarar su `vault.path` (las siguientes lo heredan) y cada secreto su `path`, y `shared/secrets-hv-plan` hace una lectura por path. El máximo es 6 Key Vaults o 6 paths. Ver `secrets-kv/apps/ms-products-tbd.yml`, `secrets-hv/apps/ms-products-tbd.yml` y los archivos `*-tribu-canales-digitales-ios.yml`. Si no existe ningún archivo, el job sigue sin cargar nada, con el ambiente del job (dev → `desarrollo`, release → `calidad`, prod → `produccion`). Después, `shared/setup-artifact-registry` configura el registro de artefactos solo con `provider`, `url`, `allow-http`, `repository` (`vars.ARTIFACT_PROVIDER`, `ARTIFACT_URL`, `ARTIFACT_ALLOW_HTTP`, `ARTIFACT_REPOSITORY`) y la `technology` del workflow (`maven`, `gradle`, `npm`, `pip`, `go`, `spm`; SwiftPM solo con JFrog); las credenciales van por entorno (`ARTIFACT_USERNAME` / `ARTIFACT_PASSWORD`), desde los secretos del repo o desde estos archivos. Luego `shared/setup-github-packages` agrega GitHub Packages del owner (Maven, Gradle y npm) con el secret `GH_PACKAGES_TOKEN`.

Por plataforma hay un archivo base (`mobile-android.yml`, `mobile-ios.yml`) y, por app, `apps/<app>.yml`, que lo sobrescribe. Los pipelines móviles los cargan **antes de compilar** con `app-config` (por defecto, el nombre del repo) y la variable `SECRETS_PROVIDER`: `hv | kv | none` (por defecto `hv`); el ambiente sale de la etapa: dev → `desarrollo`, release → `calidad`, prod → `produccion`. Se leen de `main` de este repo (o de `PLATFORM_CONFIG_REF`). En Android la firma la hace el proyecto: los secretos de plataforma escriben el keystore (`config/signedkey.jks`) y exportan `ANDROID_STORE_PWD` / `ANDROID_KEY_ALIAS` / `ANDROID_KEY_PWD`, y el `signingConfig` de la app los lee (por ejemplo con un `env.properties` que mapea cada propiedad a su variable). `build-release` solo compila con la versión y falla si el AAB o el APK no salen firmados.

Requisitos: **hv** → variables `VAULT_URL`, `VAULT_PREFIX` y un AppRole por clave y ambiente, cada uno con una política de Vault que solo lea sus rutas: secretos de organización `<DEV|QA|PROD>_<clave>_VAULT_ROLE_ID` / `_VAULT_SECRET_ID` (dev, release y prod). La clave de cada repo sale del catálogo [`config/vault-approles.yml`](#catálogo-de-approles-de-vault); `validation` la resuelve (output `vault-key`) y falla si ninguna regla aplica o si es ambigua; los orquestadores piden el secreto con `secrets[format('DEV_{0}_VAULT_ROLE_ID', …)]`. Cada secreto va con visibilidad *selected repositories* limitada a los repos de su clave (lo mantiene `github-org-vault-secrets` de platform-selfservice), así un repo no puede leer el AppRole de otro; **kv** → secretos `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` de una identidad con *Key Vault Secrets User*. La App de plataforma necesita *Contents: read* sobre `platform-workflows`.

### Runners por tipo de job

Cada job del orquestador recibe su runner desde variables del repo o de la organización, según el tipo de job y el ambiente. El orquestador evalúa las variables cuando arranca cada job, así que un cambio de runner se aplica al relanzar solo el job que falló, sin volver a correr `validation`. `validation` corre siempre en `ubuntu-24.04`. Reemplaza a `RUNNER_LINUX` y `MACOS_RUNNER`.

| Tipo | Jobs |
|---|---|
| `DEFAULT` | Jobs de control del orquestador (gates, resolve, PR gate) y el valor que heredan los demás tipos Linux |
| `BUILD` | Build y empaquetado (`backend-ms-*-build`, `backend-fun-build`, `library-build`, `mobile-android-package`, `mobile-react-native-android-package`) |
| `QUALITY` | Pruebas unitarias, Sonar y lint (`quality-*`) |
| `SECURITY` | SAST, SCA, secretos, imagen y DAST (`security-*`, incluido `security-dast`) |
| `TEST` | Pruebas sobre el ambiente desplegado: regresión y performance (`testing-*`) y caos (`chaos-*`) |
| `DEPLOY` | Despliegue, publicación y distribución (`deploy-config-backend-ms`, `backend-ms-aks-deploy`, `backend-ms-appservice-deploy`, `backend-ms-ocp-deploy`, `backend-fun-deploy`, `backend-api-deploy`, `library-publish`, `mobile-*-distribute`) |
| `MACOS` | Jobs de iOS (build, quality, security y distribución); ARC solo crea runners Linux |

Orden de búsqueda para un job de tipo `<TIPO>` en el ambiente `<AMBIENTE>` (`DEV`, `QA` o `PROD`; el PR y feat usan `DEV`, el rollback el ambiente que elige):

1. `RUNNER_<TIPO>_<AMBIENTE>`
2. `RUNNER_<TIPO>`
3. `RUNNER_DEFAULT_<AMBIENTE>`
4. `RUNNER_DEFAULT`
5. `ubuntu-24.04`

`MACOS` no hereda de `DEFAULT`: `RUNNER_MACOS_<AMBIENTE>`, `RUNNER_MACOS` y `macos-15`. Las variables del repo ganan a las de la organización, así que la organización puede fijar el valor base (por ejemplo `RUNNER_DEFAULT`) y cada repo solo lo que cambia. Las del repo se cargan desde platform-selfservice: las comunes de una vertical (y de un dominio dentro de ella) en `vars/_verticales/<cp_vertical>/repo.yml` y `vars/_verticales/<cp_vertical>/<dominio>/repo.yml`, y las propias en `vars/<repo>/repo.yml`, que ganan. El valor es el label del runner: con ARC, el nombre del scale set (por convención `rg-<clave>-<dominio>-<ambiente>`).

```yaml
# vars/_verticales/tribu-canales-digitales/backend-ms/repo.yml
RUNNER_DEFAULT_DEV: rg-cd-backend-dev
RUNNER_DEFAULT_QA: rg-cd-backend-qa
RUNNER_DEFAULT_PROD: rg-cd-backend-prod
RUNNER_DEPLOY_PROD: rg-cd-backend-deploy-prod
RUNNER_TEST: rg-cd-backend-dev
```

Un label que no existe deja el job en cola esperando un runner. Solo quedan en `ubuntu-24.04` fijo `validation` y los jobs de plataforma que no dependen del repo (`platform-change`, `platform-release-*`, `platform-security-gate`, `shared-cherry-pick`). Los jobs que necesitan llegar al clúster (deploy en AKS, regresión, performance, caos y DAST por port-forward) usan el runner de su tipo: la variable debe apuntar a un runner con acceso a la red del AKS.

### Catálogo de AppRoles de Vault

`config/vault-approles.yml` decide qué AppRole de Vault recibe cada repo. Lo leen `validation` (desde `PLATFORM_CONFIG_REF`, por defecto `main`), `github-repo-create` / `github-repo-adopt` y `github-org-vault-secrets`, así que lo que pide el pipeline y a quién se le da acceso salen de la misma fuente. Cambios por PR con revisión de DevSecOps.

```yaml
rules:
  - key: CD
    match:
      cp_vertical: tribu-canales-digitales
  - key: CDCASH
    match:
      cp_vertical: tribu-canales-digitales
      cp_squad: cash
  - key: UR
    match:
      cp_vertical: tribu-canales-tradicionales

repos:
  ms-legacy-pagos: UR
```

Resolución: primero la excepción por nombre en `repos`; si no, la regla cuyo `match` cumple más custom properties (en el ejemplo, el squad `cash` usa `CDCASH` y el resto de canales digitales `CD`). Una clave por squad o team lleva también `cp_vertical` en el `match` (como `CDCASH`): así tiene dos propiedades y gana a la de la vertical; con solo `cp_squad` o `cp_team` empataría con la de la vertical y `validation` fallaría por ambigüedad. Si ninguna regla aplica, o dos reglas igual de específicas dan claves distintas, `validation` falla con el motivo; no hay clave por defecto. Claves: mayúsculas y dígitos, 1-10.

### Versión certificada (tag final) y GitHub Release

El tag `vX.Y.Z` se crea en el pipeline de **release**, después de los gates y de la **aprobación de QA**; el Release se marca **Latest** solo **después de verificar prod**:

1. `gates` (release): regresión, k6, chaos y DAST en verde (según la familia). Si fallan, el sign-off ni se ofrece.
   - **Análisis del release** (`quality` y `security`, los mismos del PR, antes del tag rc; el job `deploy-config` (`deploy-config-backend-ms.yml`) corre solo en el PR: en el release los values los valida el *Helm checks* del build con los values GitOps y el chart del momento): bloquean el release las pruebas o el build que fallan, los secretos detectados (gitleaks, en `validation`) y los CVE CRITICAL o HIGH con versión corregida (SCA con Trivy, `ignore-unfixed`). El **Quality Gate de SonarQube** (deuda, cobertura, code smells, hallazgos) corre en modo `report` (`quality-gate-mode`): no rompe, solo deja su estado en el output `sonar-quality-gate`.
   - Lo que no bloquea se cuenta: `security-<familia>` expone `sast-findings` (alertas **abiertas** de CodeQL high o critical en la ref del release; las descartadas no cuentan) y `sca-findings` (vulnerabilidades MEDIUM o superiores que no bloquearon: sin fix o bajo el umbral). Los falsos positivos se marcan en la herramienta (CodeQL: *dismiss*; Trivy: `security/sca-scan/exceptions/<repo>.trivyignore` con vencimiento; Sonar: *False positive* / *Won't fix*) para no aprobarlos en cada versión. En el PR el Quality Gate sigue bloqueando.
2. Aprobaciones del release:
   - **`security-gates`** (`platform-security-gate`): corre apenas termina el análisis, en paralelo al deploy y las pruebas de qa, así seguridad aprueba mientras QA prueba. El step *Evaluate findings* resume SAST, SCA y Quality Gate en el resumen del run. Si SAST o SCA dejaron hallazgos (output `findings` de `security-<familia>`), el job usa el environment **`security-approval`** (reviewers: `security-glb`, sin autoaprobación) y espera esa aprobación; si no, corre sin environment. Con hallazgos, *Check reviewers* comprueba que el environment tenga revisores: si no los tiene, falla en vez de pasar sin aprobación.
   - **`release-gate`** (`platform-release-gate`, job **QA sign-off**, environment **`release-approval`**, reviewers: `<vertical>-qa`): espera a los gates de qa y a `security-gates`. Si el Quality Gate de Sonar salió `ERROR`, QA lo ve en el resumen y lo acepta al aprobar. Comprueba que el rc sea el último de su versión y, con el token de la App de plataforma, `release/release-tag` crea el tag sobre el commit del rc y el Release como **pre-release** (Functions y mobile: con los assets del rc, sha256 verificado).
3. `workflow-prod.yml` → `validation`: `release-readiness` exige que el tag exista, que su Release siga en pre-release y lo haya creado la App (un tag creado a mano no se despliega), resuelve el rc de origen y, con `require-merged-to`, que el commit esté en esa rama.
4. Job `approval` con el environment **prod-approval** (reviewers de prod) y después deploy de prod (`backend-ms-aks-deploy` · `backend-fun-deploy` · `mobile-<plataforma>-distribute` · `library-publish`), verificación y smoke. Rollback y halt piden la misma aprobación cuando el ambiente es prod.
5. `publish` (`platform-release-publish`): solo si prod pasó, `release/release-publish` marca el Release como **Latest**.

Integraciones (cada una se activa al definir su variable; sin ella el flujo no cambia):

- **Jira** (`JIRA_BASE_URL`): en el **PR**, `PR lint` valida en Jira los tickets del título y la rama (deben existir, no estar cerrados y no ser épicas; si no, el PR falla; si Jira no responde, solo avisa). Las transiciones por PR y por despliegue se dejan a Jira Automation con los eventos de GitHub for Jira (ver *Modelo de tickets*). En release, las claves de ticket (`PROJ-123`) de los commits entre lo que está en prod (último Release publicado) y la nueva versión reciben en el sign-off de QA la fixVersion `<servicio>-vX.Y.Z` (se crea si falta), un comentario y la transición `JIRA_TRANSITION_QA`; al publicar prod, comentario, transición `JIRA_TRANSITION_PROD` y la versión marcada como liberada. Un error de Jira avisa pero no corta el release.
- **Panel de despliegues de Jira** (Jira Cloud): con la app **GitHub for Jira** instalada en la organización, cada ticket muestra sus PRs, builds y despliegues. Los despliegues salen de los Deployments de GitHub, que solo registran los jobs que despliegan (`dev`, `qa`, `prod`); los de build y aprobación usan `deployment: false` y no aparecen.
- **Modelo de tickets**: el PR lleva la clave de una historia, tarea o bug, o la de una **subtarea** cuando la historia se parte en varios PR (una subtarea por PR; los pasos dentro del mismo PR no son subtareas). Una pieza que se entrega sola o vive en otro repo (backend y frontend) es una historia o tarea propia bajo una épica; las épicas nunca van en el PR. La fixVersion y las transiciones de QA y prod siempre caen en la historia: `jira-sync` resuelve cada subtarea a su padre. Configurar el squash merge con el mensaje "Pull request title" (o "title and description") para que el commit en `main` lleve solo la clave del PR. Estados recomendados: Por hacer → En curso → En revisión → Integrado → En QA → Listo para prod → Hecho (solo Hecho en la categoría Done; bloqueos con la marca, no con un estado). Reglas de Jira Automation (con GitHub for Jira; `dev` = development, `qa` = testing, si no, mapear en `.jira/config.yml`):
  1. *Branch created*: el issue → En curso; si es subtarea, también el padre si está en Por hacer.
  2. *Pull request created*: el issue → En revisión (la historia con subtareas no pasa por En revisión).
  3. *Pull request merged*: subtarea → Hecho.
  4. *Deployment successful* (development): historia, tarea o bug → Integrado; si es subtarea, el padre → Integrado cuando todas sus subtareas están en Hecho.
  5. *Deployment successful* (testing): el issue o el padre de la subtarea → En QA.
  Listo para prod (`JIRA_TRANSITION_QA`) y Hecho (`JIRA_TRANSITION_PROD`) los aplica el pipeline.
- **Ivanti** (`IVANTI_BASE_URL`): `change-open` antes del deploy de prod y `change-close` después (`platform-change.yml`).
- **Teams** (`TEAMS_WEBHOOK_URL`): sign-off de QA, prod publicado, prod fallido o no ejecutado, drift de Terraform y credenciales por vencer.

Si prod falla, el Release queda en pre-release y se reintenta ejecutando `workflow-prod.yml` con la misma versión. Si `vX.Y.Z` ya está publicada, prod se niega: para volver atrás se usa `rollback`. Si hace falta un cambio de código después del sign-off, sale como `vX.Y.(Z+1)`. Un sign-off que espera aprobación vence a los 30 días (límite de GitHub): se re-ejecuta el job `QA sign-off` del run o se lanza un nuevo release.

Requisito: la App de plataforma necesita **Contents: write** en los repos de servicio. El ruleset `platform-tags` ya permite crear `v*` (solo bloquea borrar y mover). Environments `prod` (sin reviewers) y `prod-approval` (reviewers de prod): deployment refs `main` y tags `v*` (`github-repo-environments`).

**Login a Azure de las apps: según `SECRETS_PROVIDER`.** La variable `SECRETS_PROVIDER` (repo u organización; por defecto `hv`) define de dónde salen los secretos de la app y cómo entran a Azure los pipelines de apps (build de microservicios, `backend-ms-aks-deploy`, `backend-fun-deploy`, `backend-api-deploy`, `backend-api-publish`, `chaos-backend-ms` y `testing-backend-*`), con `shared/platform-azure-login`: `hv` → secretos de HashiCorp Vault y login con **service principal**, con `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`, `AZURE_TENANT_ID` y `AZURE_SUBSCRIPTION_ID` leídos de Vault (declarados en `secrets-hv/backend-ms.yml`, `backend-fun.yml` y `backend-api.yml`, path `apps-integradas/plataforma/azure` del mount del ambiente; tenant y subscription pueden seguir como secretos de GitHub). Un solo service principal con todos los permisos (push a ACR, AKS, Functions, APIM): no hacen falta `AZURE_CLIENT_ID_CI/DEV/QA` ni `AZURE_CLIENT_SECRET_*`. `kv` o `none` → secretos de Azure Key Vault (o ninguno) y login **OIDC** como hasta ahora (`AZURE_CLIENT_ID_<X>` o la identidad de `AZURE_GH_IDENTITIES`). shared-validation avisa según el modo: con `hv` revisa `VAULT_URL` y los AppRole de dev y qa; con `kv`, las identidades OIDC. Los workflows de plataforma y autoservicio (`platform-infra-stack`, `platform-runner-image`, `platform-terraform-test`, `platform-tools-*`, `workflows-self-service-*` de Azure y AKS) no cambian: siguen con `shared/azure-login` y la variable `AZURE_AUTH_TYPE` (`oidc` por defecto o `service-principal` con `AZURE_CLIENT_SECRET`; Terraform usa `ARM_CLIENT_SECRET` en lugar de `ARM_USE_OIDC`).

**Environments y OIDC.** Los jobs que leen de Azure declaran el environment del ambiente: build y package lo derivan de `config-environment` (`desarrollo` → `dev`, `calidad` → `qa`, `produccion` → `prod`), y deploy, API y regresión lo reciben en `environment`. Así el `sub` del token es `environment:<ambiente>:job_workflow_ref:<workflow reutilizable>`, estable en cualquier rama o tag, y cada ambiente puede tener su identidad en Azure. Por eso `prod` no tiene reviewers: los tiene `prod-approval`, que solo usa el job `approval` y no lee secretos. Las dos aprobaciones siguen el mismo patrón: `release-approval` (sign-off de QA) y `prod-approval`, ambas con `deployment: false`.

### Cherry-pick (TBD)

En TBD los fixes van primero a `main`. Para llevar un fix a la rama de estabilización:

1. El PR a `main` se titula `fix(...): ... [TICKET]` y lleva uno de estos labels **antes del merge**:
   - `cherry-pick`: todas las ramas `release/X.Y.Z` activas, es decir, cuyo `vX.Y.Z` aún no está publicado.
   - `cherry-pick/X.Y.Z`: esa rama concreta.
2. Al fusionarse, el push a `main` dispara `workflow-dev.yml`. En TBD, `workflow-<familia>-dev` tiene un job **`cherry-pick`** en paralelo a build/deploy (no los bloquea) que llama a `shared-cherry-pick.yml`. Este busca el PR que fusionó el commit y, si tiene el label, aplica el cambio en `release/X.Y.Z`:
   - **Sin conflictos:** la App agrega el commit **directo** en `release/X.Y.Z`, sin PR (el código ya se revisó en el PR a `main`). Lleva el título del PR original y la marca `(cherry picked from commit <sha>)`, y el PR original recibe un comentario con el sha.
   - El commit lo crea la App por la API, así que queda firmado.
   - La entrada del CHANGELOG se copia bajo `## [X.Y.Z]` / `### Fixed` de la rama.
   - Si el ruleset rechaza el push (la App no está en su bypass), abre el PR `hotfix/<X.Y.Z>-pr-<N> → release/X.Y.Z` con auto-merge (squash), como con `on-clean: pr`.
3. Ese push a `release/*` dispara `workflow-qa.yml`, que genera el `rc.N+1`, y el flujo sigue: qa → gates → prod.

No requiere ningún workflow extra en el repo del servicio: todo vive en los pipelines centrales.

**Con conflictos** (fuera del CHANGELOG):
- Se abre el PR `hotfix/<X.Y.Z>-pr-<N> → release/X.Y.Z` **en borrador**, con el título y la descripción del PR original, con un commit que contiene las marcas `<<<<<<<` / `>>>>>>>` y la lista de archivos.
- El autor del fix recibe un comentario con los pasos: `git switch hotfix/X.Y.Z-pr-N`, resolver, commit firmado, push y *Ready for review*.
- `pr-governance` bloquea el PR mientras queden marcas de conflicto.
- Si el conflicto no es representable (archivo binario o borrado), comenta los pasos de `git cherry-pick -x` a mano y el job falla. También falla si el commit toca ejecutables, symlinks o submódulos.

**A demanda: platform-selfservice → `github-repo-cherry-pick`** (repositorio + número del PR). Sirve si el label se puso después del merge, para reintentar o para elegir otra rama (`target-branch`). Corre con la App de selfservice, que no está en el bypass, así que siempre abre PR (`on-clean: pr`). Es idempotente: si el PR de cherry-pick ya existe o el cambio ya está en la rama, no hace nada.

**Controles:** el commit directo pasa por *Check branch base* de `workflow-qa.yml` (commit firmado de la App). En un PR `hotfix/* → release/*`, `pr-governance` exige al menos un commit con la marca `(cherry picked from commit <sha>)` y que cada sha marcado ya esté en `main`. Los commits sin marca encima (resolución de conflictos) se permiten y se listan para la revisión. En cualquier PR, bloquea marcas de conflicto sin resolver.

**Excepción: bug que solo existe en la release.** Si en `main` ese código ya cambió y el fix no aplica, se abre un PR `fix/* → release/X.Y.Z` directo. `pr-governance` solo lo acepta con el label `release-only`, puesto por alguien con rol *maintain* o *admin* que no sea el autor del PR. Tras poner el label, se re-ejecuta el check (lee los labels en vivo).

### Corte de release

**platform-selfservice → `github-repo-release-cut`** (repositorio, tipo, versión opcional). Es el camino recomendado para crear `release/*` y `hotfix/*` (también se pueden crear a mano, pero la validación rechaza las que no parten de su base). Igual que el cherry-pick, no requiere nada en el repo del servicio:

| `type` | Sale de | Rama | Versión por defecto | CHANGELOG |
|---|---|---|---|---|
| `release` | `main` | `release/X.Y.Z` | Por commits desde la última publicada: `!`/`BREAKING CHANGE` → major, `feat` → minor, resto → patch | `[Unreleased]` pasa a `## [X.Y.Z] - fecha` en la rama, y el mismo cambio llega a `main` por el PR `chore(release): version X.Y.Z` (auto-merge tras revisión) |
| `hotfix` | Tag publicado (`from-tag` o el último) | `release/X.Y.Z` | Patch siguiente | Sección vacía `## [X.Y.Z] - fecha`; el cherry-pick la llena |

- La rama nueva dispara `workflow-qa.yml`: `vX.Y.Z-rc.1` → qa → gates → prod.
- Hotfix de una versión en producción: release-cut `hotfix`, el fix a `main`, y `github-repo-cherry-pick` con `target-branch: release/X.Y.Z` (o el label `cherry-pick/X.Y.Z`). Cada cherry-pick genera el siguiente rc.
- Rechaza versiones no mayores que la última publicada, ramas o tags `vX.Y.Z` ya existentes y un `[Unreleased]` vacío. Avisa si hay otras ramas release activas.
- Si `version` se deja vacía y no hay versiones publicadas, usa la primera versión del CHANGELOG (primer release).
- Los commits los crea la App por GraphQL (firmados). Como `release/*` exige PR, el commit se crea en una rama de trabajo y la rama release se crea apuntando a él.

**Base de la rama:** `shared-validation` (etapa release, paso *Check branch base*) revisa los commits que la rama no comparte con su base esperada (`main`) ni con una versión publicada `vX.Y.Z`. Cada uno debe ser un merge de PR hecho en GitHub (committer `noreply@github.com` y `(#N)` o `Merge pull request #N`) o un commit firmado de una App (release-cut, cherry-pick, fleet patch). Si la rama se creó desde una `feature/*` u otra rama, o tiene commits locales empujados, el release falla antes de desplegar en qa. Crear la rama sigue permitido para quien tenga write.

**Requisitos** (los aplica selfservice al crear o re-proteger el repo, con Terraform o con la API de GitHub):
- Labels `cherry-pick` y `release-only` en los repos TBD. Los `cherry-pick/X.Y.Z` se crean a mano si se usan.
- *Allow auto-merge* activado. Si no lo está, el PR queda esperando el merge manual.
- La App de selfservice con *Contents* y *Pull requests: write* (cherry-pick y release-cut se ejecutan desde platform-selfservice).
- La App de pipelines en el bypass del ruleset `platform-release-branches` (variable `PLATFORM_APP_SLUG`, default `<owner>-platform-pipelines`). Sin ella, el cherry-pick sin conflictos abre PR. `github-repo-diagnose` lo comprueba.

**Ramas `release/*` y `hotfix/*`** (ruleset `platform-release-branches`):
- Las puede crear cualquiera con write; la validación exige que partan de su base (ver *Base de la rama*).
- Todo entra por PR revisado con el check `PR / PR gate`; con `PLATFORM_REQUIRED_REVIEWERS` cada equipo (QA, Seguridad, DevSecOps en `.github/`) aprueba por separado, sin que la aprobación del codeowner cuente por otro. La única excepción es la App de pipelines (bypass), que agrega directo el cherry-pick sin conflictos de un fix ya revisado en `main`.
- Riesgo del bypass: `PLATFORM_APP_PRIVATE_KEY` llega a los workflows del servicio (`secrets: inherit`), así que quien pueda cambiar un workflow que la use podría empujar a `release/*` sin revisión. Lo acotan *Check branch base* y la revisión de `.github/` por CODEOWNERS de plataforma.
- Se pueden borrar tras liberar.
- El corte lo hace `release-cut` (ver arriba): crea la rama sobre un commit firmado con el CHANGELOG ya ajustado y lleva ese cambio a `main` por PR.

**Rollback en prod:** solo hacia versiones con Release **publicado**. Se descartan las que quedaron en pre-release porque su despliegue a prod no se verificó:
- AKS: `gitops-history` las salta al elegir la versión por defecto y rechaza un `target-version` sin publicar.
- Functions: se rechaza un `target-version` sin publicar.

### Herramientas de plataforma con Terraform

**Actions → platform-tools-install → Run workflow**: `environment` (`tools | dev | qa | prod`), `tools` (ej. `sonarqube,nexus`), `command` (`plan` por defecto, `apply`, `destroy`). Una ejecución por herramienta, en serie, cada una con aprobación del environment **`platform-tools-<env>`**. Se niega si la herramienta está habilitada en Argo CD para ese clúster (ver `platform-charts/README.md`).

Configuración: variables `PLATFORM_APP_CLIENT_ID`, `TFSTATE_RESOURCE_GROUP`, `TFSTATE_STORAGE_ACCOUNT` (opcional `TFSTATE_CONTAINER`), `AKS_RESOURCE_GROUP_<ENV>` / `AKS_CLUSTER_NAME_<ENV>` (incluye `_TOOLS`; obligatorias, sin default); secret `PLATFORM_APP_PRIVATE_KEY`; y en cada environment `platform-tools-<env>`: reviewers de plataforma y `AZURE_CLIENT_ID` / `AZURE_TENANT_ID` / `AZURE_SUBSCRIPTION_ID` de una identidad con federated credential `repo:<org>/platform-workflows:environment:platform-tools-<env>`, **Storage Blob Data Contributor** sobre el contenedor de state y **Azure Kubernetes Service RBAC Cluster Admin** (o equivalente) en el AKS.

## Port

Desactivado en los workflows (ver `port/README.md`). `port/`: blueprints `service` (familia, stack, estrategia), `release` (rc → liberado, gates, tipo de artefacto) y `deployment` (ambiente, runtime `aks | azure-functions | android | ios`, deploy/rollback, build number), scorecard `release-readiness` y mapeo de la integración GitHub por prefijo de repo y topics.

## Reglas

- `permissions: contents: read` a nivel de workflow; cada job amplía solo lo necesario.
- `secrets: inherit` solo en caller → orquestador y orquestador → `shared-validation`; los workflows de dominio reciben secretos explícitos. Los de producción son secrets del environment `prod` del servicio.
- Referencias internas por tag inmutable (workflows `@main`, actions `@main`); terceros por SHA.
- Los orquestadores se generan con un script y se validan con actionlint, yamllint y zizmor en `self-lint.yml`.

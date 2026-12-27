# Port · modelo del portal

> **Desactivado.** Los workflows ya no reportan a Port: se quitaron los inputs `port-enabled`, los secretos `PORT_CLIENT_ID` / `PORT_CLIENT_SECRET` y los steps. La action `platform-engineering/port-report`, los blueprints y el scorecard se conservan como referencia para retomarlo.

Port es el portal interno de desarrolladores: catálogo de servicios, versiones, despliegues por ambiente y scorecards de preparación para producción alimentados por el pipeline.

```mermaid
flowchart LR
  service["service<br/>(integración GitHub)"]
  release["release<br/>version · status · image · gates"]
  deployment["deployment<br/>servicio-ambiente · version · status"]
  release -->|service| service
  deployment -->|service| service
  deployment -->|release| release
```

| Momento del pipeline | Workflow | Entidad |
|---|---|---|
| Imagen publicada (rc / dev) | `backend-ms-{aks|ocp}-build.yml` (job build, publish) | `release` · status `built`, digest, firmada, SBOM |
| Gates de qa terminados | job `gates` de `workflow-backend-ms-aks-qa` | `release` · regression, performance, chaos, dast |
| Release final | `platform-release-publish.yml` | `release` · status `released`, promovida desde rc |
| Cada despliegue o rollback | `backend-ms-aks-deploy.yml` · `backend-fun-deploy.yml` · `mobile-<plataforma>-distribute.yml` | `deployment` `<servicio>-<ambiente>` · versión, resultado y `changeType` |

El scorecard `release-readiness` clasifica cada release: Bronze (firma + SBOM), Silver (regresión + DAST), Gold (k6 + chaos).

## Instalación

1. Crear los blueprints en este orden: `service`, `release`, `deployment` (UI → Builder → Edit JSON, o `POST /v1/blueprints`).
2. Crear el scorecard: `POST /v1/blueprints/release/scorecards` con `scorecards/release-readiness.json`.
3. Instalar la integración GitHub de Port y aplicar `port-app-config.yml`.
4. En cada repo de servicio: secrets `PORT_CLIENT_ID` y `PORT_CLIENT_SECRET` (Port → Credentials) y `port-enabled: true` en `workflow-dev.yml`, `workflow-qa.yml`, `workflow-prod.yml` y `workflow-rollback.yml`.

El reporte a Port nunca bloquea el pipeline (`fail-on-error: false` en `platform-actions/platform-engineering/port-report`).

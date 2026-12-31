# iHub Repository

This is the official repository for the iHub LDRD project. iHub is a platform to discover, share and interact with services and their capabilites within the INTERESECT ecosystem. The project's goals over the next two years are to develop and add two core services to INTESERCT: (1) a marketplace and (2) a campaign builder. We hope iHub to evolve beyond these two core services in the future.

This repository is setup as a monorepo using [Turborepo](https://turbo.build/). All services that are apart of iHub are contained in this repository.

## Required Software for Development

- [pnpm](https://pnpm.io/): a fast, disk space efficient package manager (alternative to npm).
- [PDM](https://pdm-project.org/en/latest/): python packaging and dependency management made easy
- [docker](https://www.docker.com/): containerization software.
- [docker compose](https://docs.docker.com/compose/): containerization software.

## Optional Software

- [Ollama](https://ollama.com/): run large language models locally.

## What's inside?

This repository includes the following:

### Main Services

- `apps/frontend/hub`: iHub UI built with [Next.js](https://nextjs.org/)
- `apps/backend/server`: iHub backend server for to serve necessary endpoints.
- `apps/backend/jupyter_hub`: JupyterHub configuration and runtime files.
- `apps/backend/nginx`: Reverse proxy for production deployment

### Shared

- `packages/ui`: shared react component folder.
- `packages/utils`: shared frontend helpers, hooks, icons, and types.
- `packages/eslint-config`: `eslint` configurations (includes `eslint-config-next` and `eslint-config-prettier`).
- `packages/typescript-config`: `tsconfig.json`s used throughout the monorepo.

### Utilities

This Turborepo has some additional tools already setup for you:

- [TypeScript](https://www.typescriptlang.org/) for static type checking
- [ESLint](https://eslint.org/) for code linting
- [Prettier](https://prettier.io) for code formatting

## Local Developement

### Environment Files

Copy `apps/backend/server/.env.example` to `apps/backend/server/.env` and
configure it for your environment. Obtain deployment secrets through an
approved secret-management channel; never email or commit an environment file.
For setup support, contact [ihub-support@ornl.gov](mailto:ihub-support@ornl.gov).

The backend and Compose stacks accept the legacy OAuth endpoint names
`keycloak_authorize_url`, `keycloak_token_url`, and `keycloak_jwks_url` as
fallbacks for `KEYCLOAK_AUTHORIZE_URL`, `KEYCLOAK_TOKEN_URL`, and
`KEYCLOAK_JWKS_URL`, respectively. Compose also accepts the legacy spelling
`JUYTER_HUB_ADMIN_TOKEN` as a fallback for `JUPYTER_HUB_ADMIN_TOKEN`. Use the
canonical uppercase names in new configurations. Within a settings source, a
nonempty canonical value takes precedence over its legacy name; empty values
are treated as unset. Normal environment and `.env` loading rules are unchanged.
For example, a backend process environment value for `keycloak_token_url`
overrides a `KEYCLOAK_TOKEN_URL` value in `.env`.
If neither name has a nonempty value, each stack keeps its existing defaults.
The full-development stack keeps its fixed internal backend OAuth endpoints;
its JupyterHub endpoints use the configured values. Legacy names remain
supported with no removal deadline.

Project file uploads are limited to 10 MiB by default. To change the limit, set
`PROJECT_FILE_UPLOAD_MAX_BYTES` to a positive integer representing the maximum
raw file size in bytes. Nginx derives a JSON/base64 request-envelope limit from
that value for backend project-file uploads under `/api`: four times the
ceiling of the raw byte count divided by three, plus 46 bytes for the request
JSON and 1 KiB of headroom. Editor saves through `/api/v1/contents/save/` (and
requests under `/ijupyterhub/`) receive a separate worst-case allowance of
twice the raw byte count, plus the same 46 bytes and 1 KiB, so quote- or
backslash-heavy text remains within the limit after JSON escaping. The backend
still enforces the raw limit on base64 uploads to that route. The production
and full-development Compose stacks pass the root `.env` value to both the
backend and Nginx automatically. With
the lightweight `docker-compose.dev.yml` stack, set the same value in the root
`.env` for Nginx and in `apps/backend/server/.env` for the host-run backend,
then restart both services. Rebuild and recreate Nginx after changing the value
or its configuration template.

### Package Install

Install packages for the frontend and backend:

```
cd ihub-services
pnpm install
```

Note: backend server packages are installed using _pdm_.

### LLM Development with Ollama

If wanting to use the the LLM application on the dashboard, you will need to install [Ollama](https://ollama.com/).
The app currently uses the **llama3.2 (3b)** model. Download the model first by running:

`ollama pull llama3.2`

Ollama runs in the background on **port: 11434**.

### Local Development

Bring up the development services first (e.g. databast, nginx-dev, etc...):

```
docker compose -f docker-compose.dev.yml up --build -d
```

Inspect the development proxy with its Compose service name:

```
docker compose -f docker-compose.dev.yml logs nginx-dev
```

Start up the development environment:

```
pnpm run dev
```

Go to:

- [http://localhost:8080](http://localhost:8080) - UI
  - Use the synthetic credentials configured by the local development fixture.
- [http://localhost:8080/docs](http://localhost:8080/docs) - backend endpoints
- [http://localhost:3003](http://localhost:3003) - Docsify docs (via `pnpm run docs`)

#### Chrome HTTP requirement

Both local Compose variants use HTTP and WebSockets without local TLS. Always
open the Hub with the explicit URL
[http://localhost:8080](http://localhost:8080); do not replace `http://` with
`https://`.

If Chrome's **Always use secure connections** setting is enabled, open
**Settings > Privacy and security > Security > Secure connections** and select
**Warns you for insecure public sites** so Chrome permits private sites such as
the local development stack to use HTTP. See
[Chrome's security settings guidance](https://support.google.com/chrome/answer/10468685?co=GENIE.Platform%3DDesktop)
for details.

To run applications separately:

```
pnpm run dev --filter=hub          # only bring up the Hub UI
pnpm run dev --filter=server       # only bring up the backend server
docker compose -f docker-compose.dev.yml up --build -d ihub-jupyterhub
```

JupyterHub is managed by Docker Compose rather than as a Turbo workspace
package. The focused Compose command also starts its required volume
initialization service.

### Full Containerized Local Development (dev-full)

Use this setup when you want everything running in containers, including the server, UI, campaign orchestrator, broker, and random number service.

Start from a clean state:

```
docker compose -f docker-compose.dev-full.yml down -v
docker compose -f docker-compose.dev-full.yml up -d --build
```

Inspect the full-development proxy with:

```
docker compose -f docker-compose.dev-full.yml logs nginx-dev
```

Go to:

- [http://localhost:8080](http://localhost:8080) - UI
  - Login via OIDC (happens automatically via KeyCloak as "Dev User")
- [http://localhost:8080/docs](http://localhost:8080/docs) - backend endpoints

Expected behavior after startup:

- A broker entry is auto-created and connected (label defaults to `Dev INTERSECT Broker`).
- The `random-service` service appears after lifecycle registration (may take up to 30 seconds or more...)
- The `Random_Number_Generator` capability appears once the service is registered 
- The Campaign Orchestrator is auto-registered for iHub to submit campaigns
- Can use iHub to "Launch iHub" -> OIDC Login -> Create Project -> Create Campaign -> Launch Campaign


Stop the full stack:

```
docker compose -f docker-compose.dev-full.yml down
```

### Running the Published Images (GHCR)

`docker-compose.ghcr.yml` runs the same full stack as dev-full, using the released `ghcr.io/intersect-sdk/ihub-*` images (plus required third-party dependencies and orchestrator images) so you can run locally without building from source.
It defaults to `dev_bypass` auth and only exposes the Nginx entrypoint (not intended for production use).
```
IHUB_VERSION=0.118.2 docker compose -f docker-compose.ghcr.yml up
```

Then open [http://localhost:8080/hub](http://localhost:8080/hub).
No `.env` file is required. To customize settings, copy the shared example:

```sh
cp .env.example .env
```

For a custom GHCR port, set `IHUB_HTTP_PORT` in `.env` or in the shell:

```sh
IHUB_HTTP_PORT=18080 docker compose -f docker-compose.ghcr.yml up -d
```

Open [http://localhost:18080/hub](http://localhost:18080/hub). The default
OAuth redirect, callback, unauthorized-page, and Jupyter public/callback URLs
follow `IHUB_HTTP_PORT` (default `8080`), including with a copied `.env.example`.
The lightweight and dev-full stacks continue to publish port `8080`.

Project files live in the RustFS bucket (`PROJECT_STORE=s3`, the default).
Notebook servers start from `ghcr.io/intersect-sdk/ihub-notebook`, which ships
the Jupyter server config and keeps a copy of each project a user opens under
`projects/<id>/` on their own volume, synced with the iHub API (`IHUB_API_URL`)
when a kernel starts and every 30 seconds (`IHUB_SYNC_INTERVAL`). When a file
changed in both places, the store keeps its copy and the local one is uploaded
as `<name>.conflict-<user>.<ext>`, shown with a Conflict badge in the file
tree. Releases before 0.119.0 have no notebook image; with those, set
`DOCKER_NOTEBOOK_IMAGE=quay.io/jupyterhub/singleuser:5.4.2`. The other
Compose files build the image locally as `ihub-notebook:local`.

Deployments from before 0.119.0 kept project files in the shared
`ihub-services_ihub_projects` volume, which Compose no longer mounts. Copy them
into the bucket once with `python -m ihub_server.tools.migrate_project_files`
(see Production Deployment); the volume itself is left untouched.

For another hostname or an external proxy, set explicit `OAUTH_REDIRECT_URL`,
`OAUTH_CALLBACK_URL`, `OAUTH_UNAUTHORIZED_REDIRECT_URL`, `JUPYTER_PUBLIC_URL`,
and `JUPYTER_OAUTH_CALLBACK_URL` values. Shell values take precedence over
`.env`, and explicit URL values take precedence over port-derived defaults.

Update existing `.env` files separately: changing `.env.example` does not
repair a literal `changeme` URL or a URL fixed to an old port. Use the public
URL entries from the current example. Provider credentials and endpoints marked
OAuth-only are unused in `dev_bypass`; configure them when enabling OAuth.
Replace all development URLs, secrets, and provider credentials before using a
production deployment.

#### Paths fixed at image build time

The frontend images bake some values in when they are built. Any proxy or
Kubernetes ingress in front of them must keep these paths, and changing a
value means rebuilding the image:

- **Hub UI** is built with Next.js `basePath: '/hub'`
  (`apps/frontend/hub/next.config.mjs`), so it must be served at `/hub`. Its
  probe endpoint is `/hub/health`.
- **Marketplace UI** is served at `/`. Its probe endpoint is `/health`.
- **`NEXT_PUBLIC_VERSION`** is inlined into the Hub's browser bundle at build
  time; setting it on a running container has no effect. Published images use
  the release version.

The docs page loads docsify, its theme, and the Markdown pages from relative
paths, so it is not tied to the `/docs/` prefix that Compose uses.

#### JupyterHub image user

The `ihub-jupyterhub` image runs as the numeric non-root user `1000:100` so
Kubernetes `runAsNonRoot` can verify it. Earlier images ran as root.

- **Compose** runs the container as root (`user: "0:0"`) in every Compose file
  in this repository. DockerSpawner starts notebook servers through the
  mounted host Docker socket, which is root-equivalent access anyway. A custom
  Compose file or `docker run` command that mounts the socket must set the
  same override; otherwise the hub cannot spawn servers.
- **Upgrading** a deployment that keeps the root override needs no changes;
  that covers every Compose file in this repository. Keep `user: "0:0"`
  whenever the hub uses DockerSpawner: uid `1000` cannot use the Docker
  socket, so the hub would start but fail to spawn any server. Only when
  moving the hub to a setup without the socket (for example, Kubernetes with
  KubeSpawner) should you run an existing data volume as `1000:100`. First
  give that user the files the old root image created. Compose prefixes the
  volume with the project name (`ihub-services_ihub_jupyter_data` for
  `docker-compose.ghcr.yml`); find yours with `docker volume ls`:

  ```sh
  docker run --rm -v ihub-services_ihub_jupyter_data:/data alpine \
    chown -R 1000:100 /data
  ```
- **Kubernetes** volume mounts do not inherit the image's `/data` ownership.
  Make `/data` (hub database and cookie secret) writable by uid `1000` or gid
  `100`, for example with `fsGroup: 100` or an initContainer. With
  `readOnlyRootFilesystem`, mount a writable `emptyDir` at `/tmp`, where the
  proxy PID file is written. `tests/smoke/jupyterhub_nonroot.sh` runs in CI
  and starts the image under these constraints. It checks that the hub starts
  with `/data` prepared the way `fsGroup: 100` would, and fails with a
  root-owned `/data`.

Configuration regression checks (Python standard library and Docker Compose;
the Nginx header test also needs a running Docker daemon and a local
`nginx:1.29` image, fetched with `docker pull nginx:1.29`; the Helm chart tests
need `helm` and PyYAML):

```sh
python3 -m unittest discover -s tests/config -v
node --test apps/frontend/hub/src/app/project/nginx-upload-limit.test.ts
```

### Starting Mock INTERSECT Capabilities

Mock capabilities repository can be found here: https://code.ornl.gov/intersect/ihub/mock-capabilities.

The mock capabilities have their own broker running on **port 5673**. The broker must be added before being connected to and listening to messages.
Once the broker is up, add the broker by:

1. Go to broker menu in iHub
2. _Click Add_ broker connection
3. Enter information:
   - **Name**: Mock Capabilities (or anything else)
   - **IP Address**: localhost
   - **Port**: 5673
   - **Message Protocol**: amqp0.9.1
   - **Username**: the mock fixture's `BROKER_USERNAME` value
   - **Password**: the mock fixture's `BROKER_PASSWORD` value
4. _Click Add_
5. _Click Connect_

### Production Deployment

iHub uses _Docker_ to containerize frontend/backend services and _Docker Compose_ to coordinate containers:

Before starting the production stack, set `NGINX_SERVER_NAME`,
`TLS_CERT_FILE`, and `TLS_KEY_FILE` in the root `.env`. The TLS file variables
must be absolute host paths. Compose mounts both files read-only; keep the
private key itself outside the repository and obtain it through an approved
secret-management channel.

```
pnpm run deploy:build   # builds the docker images
pnpm run deploy:up      # run docker containers with docker compose
```

When upgrading a deployment that previously allowed Guest mode, run the
following command once after the backend and JupyterHub are available:

```
docker exec ihub-server python -m ihub_server.tools.retire_guest_jupyter_access
```

This revokes legacy guest Jupyter tokens and stops the guest's running server
without deleting guest files. The command is safe to run again if the guest
account or server is already absent.

When moving a deployment from `PROJECT_STORE=jupyter` to `PROJECT_STORE=s3`,
copy existing project files from the shared `ihub_projects` volume into the
bucket before switching. The server's environment needs the
`PROJECT_STORE_S3_*` settings; drop `--dry-run` once the report looks right:

```
docker compose -f <compose file> run --rm --no-deps -e PROJECT_STORE=s3 \
  -v ihub-services_ihub_projects:/projects:ro \
  server python -m ihub_server.tools.migrate_project_files /projects --dry-run
```

Files already in the bucket are left untouched, so the command is safe to run
again. Jupyter checkpoints, symlinks and entries that are not project folders
are skipped and listed.

Nginx serves the production stack at `https://<NGINX_SERVER_NAME>`, using the
hostname configured in `.env`. HTTP requests redirect to HTTPS.

The production stack includes an Ollama container and exposes it to the Hub
through `/ihub_ollama/`. The container reserves all available NVIDIA GPUs and
stores downloaded models in the persistent `ihub_ollama_vol` volume. Models are
not downloaded automatically. After starting the stack, install the default
Hub model with:

```
docker exec ihub-ollama ollama pull llama3.2
```

Production docs endpoints:

- [http://localhost:3002](http://localhost:3002) - docs service direct port
- `https://<NGINX_SERVER_NAME>/ihub_docs/` - docs service via Nginx proxy

To **stop** or **destory** containers:

```
pnpm run deploy:stop    # stop containers
pnpm run deploy:down    # stop and destroy containers
```

### Kubernetes (Helm)

The `charts/ihub` chart deploys iHub on Kubernetes from the published images,
with KubeSpawner notebook pods and ReadWriteOnce volumes only. Keycloak, the
message broker and the campaign orchestrator come from the
[INTERSECT umbrella chart](https://github.com/INTERSECT-SDK/helm-charts).
Merging a chart version bump to `main` publishes it to
<https://intersect-sdk.github.io/ihub>; see [charts/README.md](charts/README.md)
for installation. Check chart changes with:

```sh
charts/lint-charts.sh
python3 -m unittest tests/config/test_helm_chart.py -v
```

## Contribution Guidelines

Use the following guidelines when contributing to the code base.

### Development Workflow

1. **Create issue** - select which _epic_ and _milestone_ it belongs to. Also include the ihub _labels_.
2. **Create Merge Request and Branch** - use this option when creating a new merge request. It will auto create a new branch at the same time. The commits are displayed as they are pushed to the remote branch.
3. **Review** - small changes or documentation don't require review; otherwise,
   request review from the repository's current maintainers. **Write steps** in
   the comments explaining how the feature should be tested.
4. **Merge** - **select to delete feature branch and squash commits**.
5. **Version** - update the repository version in the root `package.json`.
   For local production Compose builds, set `VERSION` in the root `.env` to
   select the displayed build version; this does not update the repository
   version or publish images.
6. **Tag** - tag the merged release commit on `main`, or follow the prerelease
   process below for a `release/X.Y.Z` branch.
7. **Notify** - message the iHub group in Teams that main has been updated and provide a link to the new tag.

The [Backend Code Checks workflow](.github/workflows/backend-checks.yaml) runs
pytest, Ruff lint and format checks, and mypy for both Python backend apps on
pull requests targeting `main` or `release/**` and pushes to those branches.
The server tests run with a disposable PostgreSQL instance in CI. See the
[backend testing instructions](apps/backend/server/README.md#running-tests)
to run the lifecycle tests locally.

### Tagging

For a stable release, tag the merged commit on `main` as `vX.Y.Z`. Use the
following versioning guide:

- major.minor.patch/bug (e.g. `v1.1.2`)
  - **major** - breaking changes. Version `v1.0.0` is the goal by end of FY25.
  - **minor** - new feature, apis, database model, etc...
  - **patch** - bug fixes, code formatting, optimizations and document updates.

For a prerelease, tag the intended commit on a `release/X.Y.Z` branch as
`vX.Y.Z-rc.N`, where `N` is the release candidate number. Pushing the branch
alone does not publish images.

The [Container Images workflow](.github/workflows/publish-images.yaml)
publishes all six iHub images to GHCR for pushed version tags, with both
`linux/amd64` and `linux/arm64` support:

- A stable tag such as `v1.2.3` publishes image tags `v1.2.3`, `1.2.3`, `1.2`,
  and `latest`.
- A prerelease tag such as `v1.2.3-rc.1` publishes image tags `v1.2.3-rc.1`
  and `1.2.3-rc.1`. It does not publish `1.2.3` or move `1.2` or `latest`.
- Pull requests targeting `main` or `release/**` that change container inputs
  build images without publishing them. A manual workflow run from a branch
  also builds without publishing.

Published frontend images derive their displayed version from the release
tag. To run a specific release candidate locally, set `IHUB_VERSION` to its
image tag, for example:

```sh
IHUB_VERSION=1.2.3-rc.1 docker compose -f docker-compose.ghcr.yml up -d
```

The [Compose Tests workflow](.github/workflows/compose-tests.yaml) runs smoke
and integration checks on pull requests targeting `main` or `release/**` and
pushes to those branches.

### Other Guidelines

- Do **not** push directly to `main` branch unless you are just making documentation (e.g. README.md) updates. Please follow **Development Workflow** guideliens to push changes to the code base.

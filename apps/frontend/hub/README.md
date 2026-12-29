# iHub User Interface

This repository is the marketplace and campaign builder UI for iHub.

## Noteable Libraries Used

- [Next.js](https://nextjs.org/)
- [Mantine UI Components](https://mantine.dev/)
- [React Flow](https://reactflow.dev/)
- [React Joyride](https://v3.react-joyride.com/)

## Getting Started

You first need to install [pnpm](https://pnpm.io/).

```
pnpm install  # if libraries are not installed
pnpm run dev  # start development server
```

Open [http://localhost:3000/hub](http://localhost:3000/hub) to view the UI.
This command starts only the Hub development server.

For the complete local environment, start the backing services, including
JupyterHub, through Docker Compose, then start the host applications from the
repository root:

```sh
docker compose -f docker-compose.dev.yml up --build -d
pnpm run dev
```

Open [http://localhost:8080/hub](http://localhost:8080/hub) through Nginx.
JupyterHub is managed by Compose rather than `pnpm run dev`. See the
[root setup instructions](../../../README.md#local-developement) for required
environment files and other development options.

## Hub Browser Tests

The Launcher tour and Project Files Playwright suites use in-memory API
fixtures, but they serve the Hub through the local Nginx proxy at
[http://127.0.0.1:8080/hub](http://127.0.0.1:8080/hub). Start the lightweight
development services from the repository root:

```
docker compose -f docker-compose.dev.yml up -d
```

Install the Chromium browser once if it is not already available, then run a
suite:

```
pnpm -C apps/frontend/hub exec playwright install chromium
pnpm -C apps/frontend/hub test:launcher-tour:e2e
pnpm -C apps/frontend/hub test:project-files:e2e
```

Each Playwright configuration starts or reuses the Hub development server on
port 3000. Reports, traces, and screenshots are written under
`apps/frontend/hub/output/playwright/`.

The fixtures fake every API request in the browser, so the suites can also run
against the Hub alone, without Nginx. Set `PLAYWRIGHT_HUB_URL` to the Hub's
URL, as CI does (`.github/workflows/frontend-checks.yaml`):

```
PLAYWRIGHT_HUB_URL=http://127.0.0.1:3000/hub pnpm -C apps/frontend/hub test:project-files:e2e
```

## Add a New Package

Be sure you are **in this folder** before installing a new library. You install a new package by:

```
pnpm add <package>    # save to `dependencies`
pnpm add -D <package>  # save to `devDependencies`
```

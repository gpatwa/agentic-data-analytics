# Contributing

## Setup

You need Python 3.12, Node 22 and, for the local services, Docker.

```bash
make install-analytics    # Python dependencies
make up                   # PostgreSQL in Docker
make dev-analytics-api    # API on port 8090
make dev-analytics-web    # web app on port 5174
```

Run `make help` for every command.

## Changes

Work on a short-lived branch and open a pull request to `main`. It merges once every check is green. Before you push:

```bash
make lint
make test-analytics
git diff --check
```

By contributing you agree that your work is licensed under Apache 2.0 (see `LICENSE`).

Deployments and Terraform changes run only on the owner's explicit request. See `CLAUDE.md` for the working rules.

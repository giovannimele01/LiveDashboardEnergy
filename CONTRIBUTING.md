# Contribuire

Riassunto del workflow (dettagli in `CLAUDE.md`).

1. **Branch** da `main` aggiornato: `feature/…`, `fix/…`, `refactor/…`, `test/…`, `docs/…`, `chore/…`.
   Mai commit o push diretti su `main`.
2. **Commit** in formato [Conventional Commits](https://www.conventionalcommits.org/), in inglese
   all'imperativo: `feat(ingestion): add …`, `fix(api): …`.
3. **Hook locali** (una volta sola):
   ```bash
   pip install pre-commit
   pre-commit install        # installa sia il hook pre-commit sia il pre-push
   ```
   - *pre-commit*: whitespace, fine file, YAML/TOML, file grandi, chiavi private, ruff + ruff-format;
   - *pre-push*: `scripts/check.sh`, cioè l'intera suite (backend: ruff, format, mypy, pytest;
     frontend: lint, typecheck, test, build). Se un controllo fallisce il push viene bloccato.
     Senza ambiente Python locale il backend viene verificato nel container Docker.
4. **Pull Request** verso `main` con il template, collegata a una issue (`Closes #N`).
   La CI deve essere verde; merge con **squash**, poi si elimina il branch.

## CI e immagini Docker

`.github/workflows/ci.yml` gira a ogni push e su ogni PR verso `main`:

| Job | Cosa fa |
|---|---|
| hygiene | gli stessi hook di pre-commit su tutti i file |
| backend | ruff, format, mypy, migrazioni Alembic e pytest su PostgreSQL 16, coverage |
| frontend | lint, typecheck, test (Vitest), build |
| docker | build delle immagini `backend` e `frontend` (solo se i job precedenti sono verdi) |

Le immagini sono pubblicate su GitHub Container Registry **a ogni push** (sulle PR vengono solo
costruite):

| Evento | Tag |
|---|---|
| push su un branch | `<branch>` (es. `feature-demo-mode`), `sha-<commit>` |
| push su `main` | `main`, `latest`, `sha-<commit>` |
| tag `v1.2.3` | `1.2.3`, `1.2`, `sha-<commit>` |

```bash
docker pull ghcr.io/<owner>/livedashboardenergy-backend:latest
```

La CI non usa segreti e non chiama mai l'API Terna (i test usano fixture registrate).

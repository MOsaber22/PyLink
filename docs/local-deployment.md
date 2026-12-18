# Finish local deployment

Choose a teammate's machine or a lab machine with Docker and permission to run the project. You can manage GitHub from your own computer. The machine that runs the local stack also runs the self-hosted deployment job.

## Run PayLink on your Windows PC without Docker

Open the repo in VS Code. Start your installed PostgreSQL service and keep your working `DATABASE_URL` in the local `.env` along with `ELECTROCO_SIGNING_SECRET` and `TOPUPNET_CALLBACK_SECRET`. With the project's virtual environment already installed, run this once from the repo root:

```powershell
.\.venv\Scripts\python.exe -m dotenv run -- .\.venv\Scripts\python.exe -m alembic upgrade head
```

Use a separate VS Code PowerShell terminal for each command:

```powershell
.\.venv\Scripts\python.exe -m uvicorn biller_mocks.electroco:app --port 8011 --env-file .env
.\.venv\Scripts\python.exe -m uvicorn biller_mocks.aquaco:app --port 8012 --env-file .env
.\.venv\Scripts\python.exe -m uvicorn biller_mocks.topupnet:app --port 8013 --env-file .env
.\.venv\Scripts\python.exe -m uvicorn main:app --port 8000 --env-file .env
.\.venv\Scripts\python.exe -m dotenv run -- .\.venv\Scripts\python.exe -m biller_integration.retry
.\.venv\Scripts\python.exe -m dotenv run -- .\.venv\Scripts\python.exe -m payment_followup.worker notifications
.\.venv\Scripts\python.exe -m dotenv run -- .\.venv\Scripts\python.exe -m payment_followup.worker reconciliation
```

Check the API from another terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/db
```

Expect `status = ok` and `database = connected`. Open `http://127.0.0.1:8000/docs` or use Postman for the payment demo. The Docker host steps below give the separate GitHub Actions deployment evidence required by the brief.

## 1. Check the Docker host

On the Docker host, start Docker Desktop in Linux-container mode on Windows or Docker Engine on Linux. From the PayLink checkout verify:

```bash
docker info
docker compose version
```

Copy `.env.example` to `.env` if needed. Set local values for `POSTGRES_PASSWORD`, `ELECTROCO_SIGNING_SECRET`, and `TOPUPNET_CALLBACK_SECRET`. For a new database, use a URL-safe database password such as a randomly generated hexadecimal value. Keep the matching PostgreSQL credentials if this checkout already uses a database volume. Then try:

```bash
docker compose up --build --detach --wait
curl -f http://127.0.0.1:8000/health/db
```

Expect `{"status":"ok","database":"connected"}`. The local OpenAPI UI is at `http://127.0.0.1:8000/docs`. [Docker Compose installation](https://docs.docker.com/compose/install/)

## 2. Enable automatic deployment from GitHub

1. A repository admin opens **Settings → Actions → Runners → New self-hosted runner** in the private team repo. Select the Docker host's OS and architecture, and run the generated download and configuration commands on that host. Add the custom label **`paylink-deploy`**. [GitHub runner setup](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/add-runners)
2. Start the runner with `./run.sh` on Linux or `run.cmd` on Windows. On Windows, run it as the signed-in user who can access Docker Desktop and install Git for Windows for the Bash workflow step. Confirm the runner appears **Idle** in GitHub with the custom label.
3. In Bash or Git Bash on the runner account, copy the local environment file to the deploy script's location:

   ```bash
   mkdir -p "$HOME/.config/paylink"
   cp -n .env "$HOME/.config/paylink/.env"
   ```

   Check that file locally. An existing file is preserved. The runner can use a different file through `PAYLINK_DEPLOY_ENV`.
4. If the manual stack is still running on port 8000, run `docker compose down` from the same test checkout. The automatic workflow uses the stable project name `paylink`.
5. In GitHub **Settings → Secrets and variables → Actions → Variables**, create the repository variable **`PAYLINK_LOCAL_DEPLOY_ENABLED`** with value **`true`**.

## 3. Deploy the reviewed release

Merge the reviewed PR into the default branch, `master`. Open its workflow in GitHub Actions and check that **build-test** passes and **deploy-local** completes on the team runner. On the Docker host, confirm the deployment:

```bash
docker ps --filter "label=com.docker.compose.project=paylink"
curl -f http://127.0.0.1:8000/health/db
```

Save that workflow link and health output as submission evidence. After two successful deployments, run `bash scripts/deploy-local.sh rollback` on the Docker host to restore the previous compatible image and Compose file. Keep both images and the persisted PostgreSQL volume.

"""CLI interface — Click commands that delegate to railguey.lib.tools.

Usage:
    railguey status /path/to/workspace
    railguey logs /path/to/workspace cerebro --lines 50
"""

import asyncio
import json
import sys

import click

from railguey import __version__
from railguey.lib import login as login_lib
from railguey.lib import tools


def _run(coro):
    """Run an async coroutine synchronously."""
    return asyncio.run(coro)


def _output(result: dict):
    """Pretty-print a tool result as JSON, exit non-zero if it carries an error.

    The "error" key is railguey's convention for tool-call failure (HTTP non-2xx,
    GraphQL errors, missing credentials, etc.). Without this exit-non-zero
    behavior, CI workflows that pipe `railguey <verb>` to a step succeed even
    when Railway returned a 404 — silently masking failed deploys.
    Caught 2026-05-02 when GHA showed green for an `upload-source` that 404'd.
    """
    click.echo(json.dumps(result, indent=2))
    if isinstance(result, dict) and "error" in result:
        sys.exit(1)


@click.group()
@click.version_option(version=__version__, prog_name="railguey")
def main():
    """railguey — project-scoped Railway management CLI."""


# ---------------------------------------------------------------------------
# CLI-backed commands
# ---------------------------------------------------------------------------


@main.command()
@click.argument("workspace")
@click.option(
    "--no-browser",
    is_flag=True,
    help="Do not open the Railway tokens page automatically (for headless / CI use).",
)
@click.option(
    "--no-popup",
    is_flag=True,
    help="Skip the GUI popup; use the terminal flow even when Tk is available.",
)
@click.option(
    "--token",
    default=None,
    help="Pre-supplied token (skips the popup and validation). For CI / scripted use only.",
)
@click.option(
    "--gh-secret",
    "github_repo",
    default=None,
    metavar="OWNER/REPO",
    help="Override the auto-detected GitHub repo for the optional Actions-secret push.",
)
@click.option(
    "--skip-validation",
    is_flag=True,
    help="Skip the Railway API round-trip used to fetch + confirm project metadata.",
)
@click.option(
    "--project-id",
    default=None,
    help="Railway project UUID — opens Project → Settings → Tokens (not account tokens).",
)
@click.option(
    "--environment-id",
    default=None,
    help="Railway environment UUID (optional query param on the Tokens page).",
)
@click.option(
    "--project-url",
    default=None,
    help="Full project Tokens page URL (overrides --project-id / --environment-id).",
)
def login(
    workspace,
    no_browser,
    no_popup,
    token,
    github_repo,
    skip_validation,
    project_id,
    environment_id,
    project_url,
):
    """Bootstrap a **project** RAILWAY_TOKEN into WORKSPACE/.env.local.

    Default flow (interactive):
      1. Opens the **project** Tokens page (or docs) — never account tokens.
         Pass --project-id / --project-url so the browser lands correctly.
      2. Tk popup: token (masked), token name, optional GitHub Actions secret.
      3. Validates via GraphQL Project-Access-Token. Account tokens fail with a hint.
      4. Confirm popup, then write .env.local (0600) and patch .gitignore.

    Examples:
        railguey login .
        railguey login . --project-id 2f79ef64-0663-4dbd-8a36-dd1e0262092a \\
            --environment-id 8b7fdf71-5e3c-4fd1-8f12-60983ff91148
        railguey login . --project-url 'https://railway.com/project/.../settings/tokens'
        railguey login . --no-popup
        railguey login . --no-browser --token "$PROJECT_TOKEN"
    """
    result = login_lib.login(
        workspace=workspace,
        open_browser=not no_browser,
        token=token,
        github_repo=github_repo,
        use_popup=not no_popup,
        skip_validation=skip_validation,
        project_id=project_id,
        environment_id=environment_id,
        project_url=project_url,
    )
    _output(result)


@main.command()
@click.argument("workspace")
def status(workspace):
    """Show status of all services in the Railway project."""
    _output(_run(tools.status(workspace)))


@main.command()
@click.argument("workspace")
@click.argument("service")
@click.option("--lines", default=100, help="Number of log lines to return.")
@click.option("--build", is_flag=True, help="Show build logs instead of deploy logs.")
@click.option("--filter", "filter_str", default=None, help="Filter log lines.")
def logs(workspace, service, lines, build, filter_str):
    """Fetch recent logs from a Railway service."""
    _output(_run(tools.logs(workspace, service, lines, build, filter_str)))


@main.command()
@click.argument("workspace")
@click.argument("service")
def deploy(workspace, service):
    """Rebuild the service's EXISTING source snapshot (non-blocking).

    Does NOT ship new code: it re-runs the build for whatever source the
    service already has (linked repo commit or previous upload) and reports
    SUCCESS even though nothing new was released. To release new commits,
    use `railguey upload-source WORKSPACE SERVICE`.
    """
    _output(_run(tools.deploy(workspace, service)))


@main.command()
@click.argument("workspace")
@click.argument("service")
def variables(workspace, service):
    """List environment variables for a Railway service."""
    _output(_run(tools.variables(workspace, service)))


@main.command("variable-set")
@click.argument("workspace")
@click.argument("service")
@click.argument("key")
@click.argument("value")
@click.option("--deploy", is_flag=True, help="Allow Railway to redeploy after the change.")
def variable_set(workspace, service, key, value, deploy):
    """Set an environment variable on a Railway service. Default: no redeploy."""
    _output(_run(tools.variable_set(workspace, service, key, value, skip_deploys=not deploy)))


@main.command("variable-delete")
@click.argument("workspace")
@click.argument("service")
@click.argument("key")
def variable_delete(workspace, service, key):
    """Delete one environment variable. Does not print the value."""
    _output(_run(tools.variable_delete(workspace, service, key)))


@main.command()
@click.argument("workspace")
def services(workspace):
    """List all services in the Railway project."""
    _output(_run(tools.services(workspace)))


@main.command()
@click.argument("workspace")
@click.argument("service")
def redeploy(workspace, service):
    """Redeploy the latest deployment (rebuilds from source)."""
    _output(_run(tools.redeploy(workspace, service)))


@main.command()
@click.argument("workspace")
@click.argument("service")
@click.option("--replicas", required=True, type=int, help="Replica count (0 = scale to zero).")
@click.option(
    "--account",
    default="greenmark",
    show_default=True,
    help="Named account in ~/.railguey/accounts.json",
)
def scale(workspace, service, replicas, account):
    """Set replica count for a service via serviceInstanceUpdate.

    Uses the railguey account token (not `railway` CLI). 0 replicas is quarantine.
    """
    # Railway rejects numReplicas=0. Empty region map removes all replicas.
    region_id = "us-east4-eqdc4a"
    region_map = {} if replicas == 0 else {region_id: {"numReplicas": replicas}}
    _output(
        _run(
            tools.service_update(
                workspace,
                service,
                account=account,
                multi_region_config=region_map,
            )
        )
    )


@main.command()
@click.argument("workspace")
@click.argument("service")
def restart(workspace, service):
    """Restart the latest deployment (no rebuild)."""
    _output(_run(tools.restart(workspace, service)))


@main.command()
@click.argument("workspace")
@click.argument("service")
@click.option("--domain", "custom_domain", default=None, help="Custom domain to add.")
@click.option("--port", default=None, type=int, help="Port to bind the domain to.")
def domain(workspace, service, custom_domain, port):
    """Generate or add a domain to a service."""
    _output(_run(tools.domain(workspace, service, custom_domain, port)))


@main.command()
@click.argument("workspace")
@click.argument("service")
def domains(workspace, service):
    """List all domains on a service with certificate + DNS state."""
    from railguey.lib import domains as domain_tools

    _output(_run(domain_tools.domains_list(workspace, service)))


@main.command("domain-status")
@click.argument("workspace")
@click.argument("service")
@click.option("--domain", "domain_str", default=None, help="Domain to check (default: first custom domain).")
@click.option("--wait", default=0, type=int, help="Poll up to N seconds until the certificate is issued or fails.")
@click.option("--interval", default=15, type=int, help="Seconds between polls when --wait is set.")
def domain_status(workspace, service, domain_str, wait, interval):
    """Show (or await) a domain's certificate and DNS record state."""
    from railguey.lib import domains as domain_tools

    _output(_run(domain_tools.domain_status(workspace, service, domain_str, wait, interval)))


@main.command("domain-delete")
@click.argument("workspace")
@click.argument("service")
@click.argument("domain_str", metavar="DOMAIN")
def domain_delete(workspace, service, domain_str):
    """Delete a domain (custom or generated) from a service by name."""
    from railguey.lib import domains as domain_tools

    _output(_run(domain_tools.domain_delete(workspace, service, domain_str)))


@main.command("environment-create")
@click.argument("workspace")
@click.argument("name")
def environment_create(workspace, name):
    """Create a new environment in the Railway project."""
    _output(_run(tools.environment_create(workspace, name)))


@main.command("service-create")
@click.argument("workspace")
@click.argument("name")
def service_create(workspace, name):
    """Create a new service bound to the project token's environment.

    The service is created with an instance ready for first deploy. Use
    `railguey upload-source` (or one-call `railguey service-bootstrap`) to
    push code and trigger the first build.
    """
    _output(_run(tools.service_create(workspace, name)))


@main.command("upload-source")
@click.argument("workspace")
@click.argument("service")
@click.option("--message", default=None, help="Optional deploy message.")
def upload_source(workspace, service, message):
    """Tarball workspace + POST to Railway /up — trigger a deploy via project token."""
    _output(_run(tools.upload_source(workspace, service, message)))


@main.command("service-bootstrap")
@click.argument("workspace")
@click.argument("name")
@click.option("--message", default=None, help="Optional deploy message.")
def service_bootstrap(workspace, name, message):
    """Create service (if absent) AND upload first source — one-call first deploy."""
    _output(_run(tools.service_bootstrap(workspace, name, message)))


@main.command("service-delete")
@click.argument("workspace")
@click.argument("service")
def service_delete(workspace, service):
    """Delete a service from the Railway project. Irreversible."""
    _output(_run(tools.service_delete(workspace, service)))


@main.command("volume-create")
@click.argument("workspace")
@click.argument("service")
@click.argument("mount_path")
def volume_create(workspace, service, mount_path):
    """Create a Railway volume and attach it to a service at MOUNT_PATH.

    Project-token-only. Default size is 50 GB. Service redeploys
    automatically once the volume is attached.
    """
    _output(_run(tools.volume_create(workspace, service, mount_path)))


@main.command("db-create")
@click.argument("workspace")
@click.argument("name")
@click.option("--database", default="railway", help="database name (default: railway)")
@click.option("--user", "db_user", default="postgres", help="db user (default: postgres)")
def db_create(workspace, name, database, db_user):
    """Provision a managed PostgreSQL service (image + volume + TCP proxy).

    Native DB setup: creates a Postgres service, a durable volume, and a public
    TCP proxy; stores DATABASE_URL + DATABASE_PUBLIC_URL as service variables.
    Read the connection with `railguey variables WORKSPACE NAME` — the secret is
    never printed here. Project-token-only.
    """
    _output(_run(tools.db_create(workspace, name, database, db_user)))


@main.command("app-create")
@click.argument("workspace")
@click.argument("name")
@click.option("--repo", required=True, help="GitHub repo source, e.g. owner/name")
@click.option("--branch", default=None, help="branch to deploy (default: repo default)")
@click.option("--volume", "volume_path", default=None, help="mount path for a durable volume, e.g. /app/media")
@click.option("--var", "vars_", multiple=True, help="service variable KEY=VALUE (repeatable). Values may use Railway refs like ${{db.DATABASE_URL}}")
def app_create(workspace, name, repo, branch, volume_path, vars_):
    """Create an app service from a GitHub repo (build + variables + volume + domain).

    Companion to db-create: Railway builds the repo (Nixpacks/Dockerfile), sets the
    given variables, optionally attaches a durable volume, and mints a public domain.
    Project-token-only; the repo must be reachable by Railway's GitHub app.
    """
    variables = {}
    for pair in vars_:
        if "=" not in pair:
            raise click.BadParameter("--var must be KEY=VALUE: %r" % pair)
        k, v = pair.split("=", 1)
        variables[k] = v
    _output(_run(tools.app_create(workspace, name, repo, variables, volume_path, branch)))


@main.command()
@click.argument("workspace")
def volumes(workspace):
    """List all volumes in the Railway project with their mount state."""
    _output(_run(tools.volumes(workspace)))


@main.command("volume-delete")
@click.argument("workspace")
@click.argument("volume_id")
def volume_delete(workspace, volume_id):
    """Delete a Railway volume. Irreversible — all data on the volume is lost."""
    _output(_run(tools.volume_delete(workspace, volume_id)))


@main.command("volume-resize")
@click.argument("workspace")
@click.argument("volume_instance_id")
@click.argument("size_mb", type=int)
def volume_resize(workspace, volume_instance_id, size_mb):
    """Resize a volume instance to SIZE_MB megabytes. Grow-only — Railway
    rejects shrink. Get VOLUME_INSTANCE_ID from `railguey volumes`."""
    _output(_run(tools.volume_resize(workspace, volume_instance_id, size_mb)))


# ---------------------------------------------------------------------------
# GraphQL-backed commands
# ---------------------------------------------------------------------------


@main.command()
@click.argument("workspace")
@click.argument("service")
@click.option("--limit", default=10, help="Number of deployments to return.")
def deployments(workspace, service, limit):
    """List recent deployments for a service."""
    _output(_run(tools.deployments(workspace, service, limit)))


@main.command()
@click.argument("workspace")
@click.argument("service")
@click.argument("deployment_id")
def rollback(workspace, service, deployment_id):
    """Roll back a service to a specific deployment."""
    _output(_run(tools.rollback(workspace, service, deployment_id)))


@main.command("deployment-stop")
@click.argument("workspace")
@click.argument("service")
@click.option("--deployment-id", default=None, help="Specific deployment. Default: latest SUCCESS.")
@click.option(
    "--account",
    default="greenmark",
    show_default=True,
    help="Named account in ~/.railguey/accounts.json (Bearer fallback).",
)
def deployment_stop(workspace, service, deployment_id, account):
    """Stop a running deployment. Does not delete the service."""
    _output(_run(tools.deployment_stop(workspace, service, deployment_id, account)))


@main.command("deployment-remove")
@click.argument("workspace")
@click.argument("service")
@click.option("--deployment-id", default=None, help="Specific deployment. Default: latest SUCCESS.")
@click.option(
    "--account",
    default="greenmark",
    show_default=True,
    help="Named account in ~/.railguey/accounts.json (Bearer fallback).",
)
def deployment_remove(workspace, service, deployment_id, account):
    """Remove a deployment from history. Does not delete the service."""
    _output(_run(tools.deployment_remove(workspace, service, deployment_id, account)))


@main.command("service-info")
@click.argument("workspace")
@click.argument("service")
def service_info(workspace, service):
    """Get detailed configuration for a Railway service."""
    _output(_run(tools.service_info(workspace, service)))


@main.command("http-logs")
@click.argument("workspace")
@click.argument("service")
@click.option("--deployment-id", default=None, help="Specific deployment ID.")
@click.option("--limit", default=50, help="Number of log entries.")
def http_logs(workspace, service, deployment_id, limit):
    """Get HTTP request logs for a service."""
    _output(_run(tools.http_logs(workspace, service, deployment_id, limit)))


@main.command("deployment-logs")
@click.argument("workspace")
@click.argument("deployment_id")
@click.option("--limit", default=100, help="Number of log lines to return.")
@click.option("--build", is_flag=True, help="Show build logs instead of deploy logs.")
@click.option("--filter", "filter_str", default=None, help="Filter log lines.")
def deployment_logs(workspace, deployment_id, limit, build, filter_str):
    """Get logs for a specific deployment by ID."""
    _output(
        _run(tools.deployment_logs(workspace, deployment_id, limit, build, filter_str))
    )


@main.command("unlink-repo")
@click.argument("workspace")
@click.argument("service")
def unlink_repo(workspace, service):
    """Disconnect a service from its linked GitHub repo."""
    _output(_run(tools.unlink_repo(workspace, service)))


@main.command()
@click.argument("workspace")
def doctor(workspace):
    """Audit a workspace for Railway deployment best practices."""
    _output(_run(tools.doctor(workspace)))


@main.command()
@click.argument("question")
@click.option(
    "--settle",
    default=3.0,
    help="Reply is done once the agent's TUI is unchanged this long (s).",
)
@click.option("--max", "max_seconds", default=90.0, help="Hard cap on total wait (s).")
@click.option(
    "--reset", is_flag=True, help="Start a fresh conversation (drop prior context)."
)
@click.option(
    "--close",
    is_flag=True,
    help="Close the chat session after answering (default: keep it open for follow-ups).",
)
def research(question, settle, max_seconds, reset, close):
    """Ask Railway's own agent a QUESTION via `ssh railway.new`.

    Product research from the vendor's agent. The chat session PERSISTS across
    calls, so the agent keeps context — ask a follow-up and it remembers. Use
    --reset to start over, --close to end the session.

    Navigation to the agent prompt is model-driven (`emux navigate`); the Q&A is
    `emux ask` (settle-based). Both need tmux + emux on PATH.

    Examples:
        railguey research "How do I add a cron schedule to a service?"
        railguey research "and how do I see its logs?"        # follow-up, same context
        railguey research "What regions can I deploy to?" --reset
    """
    from railguey.lib import research as research_lib

    _output(
        research_lib.research(
            question,
            settle=settle,
            max_seconds=max_seconds,
            reset=reset,
            keep_session=not close,
        )
    )


@main.group()
def bucket():
    """Manage Railway storage buckets."""


@bucket.command("list")
@click.argument("workspace")
def bucket_list(workspace):
    """List buckets deployed in the project token's environment."""
    _output(_run(tools.buckets(workspace)))


@bucket.command("create")
@click.argument("workspace")
@click.argument("name", required=False)
@click.option(
    "--region",
    default="sjc",
    type=click.Choice(["sjc", "iad", "ams", "sin"]),
    help="Bucket region.",
)
def bucket_create(workspace, name, region):
    """Create a bucket and deploy it to the project token's environment."""
    _output(_run(tools.bucket_create(workspace, name, region)))


@bucket.command("info")
@click.argument("workspace")
@click.argument("bucket_name")
def bucket_info(workspace, bucket_name):
    """Show bucket details."""
    _output(_run(tools.bucket_info(workspace, bucket_name)))


@bucket.command("credentials")
@click.argument("workspace")
@click.argument("bucket_name")
@click.option(
    "--reset", is_flag=True, help="Reset S3 credentials before returning them."
)
@click.option("--yes", is_flag=True, help="Confirm credential reset.")
def bucket_credentials(workspace, bucket_name, reset, yes):
    """Show or reset S3-compatible bucket credentials."""
    if reset and not yes:
        _output({"error": "Credential reset requires --yes."})
    _output(_run(tools.bucket_credentials(workspace, bucket_name, reset)))


@bucket.command("rename")
@click.argument("workspace")
@click.argument("bucket_name")
@click.argument("name")
def bucket_rename(workspace, bucket_name, name):
    """Rename a bucket display name."""
    _output(_run(tools.bucket_rename(workspace, bucket_name, name)))


@bucket.command("delete")
@click.argument("workspace")
@click.argument("bucket_name")
@click.option("--yes", is_flag=True, help="Confirm bucket deletion.")
def bucket_delete(workspace, bucket_name, yes):
    """Delete a bucket from the project token's environment."""
    if not yes:
        _output({"error": "Bucket deletion requires --yes."})
    _output(_run(tools.bucket_delete(workspace, bucket_name)))

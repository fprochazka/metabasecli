from typer.testing import CliRunner

from metabasecli import __version__
from metabasecli.cli import _hoist_global_options, app
from metabasecli.commands.resolve import parse_metabase_url

runner = CliRunner()


def test_help_lists_the_command_groups() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0, result.output
    for command in ("auth", "databases", "collections", "cards", "dashboards", "search", "resolve", "snapshot"):
        assert command in result.output


def test_version_prints_the_package_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"metabase {__version__}"


def test_global_options_move_before_the_subcommand() -> None:
    argv = ["cards", "get", "12", "--profile", "work", "--verbose", "--json", "-p=other"]

    assert _hoist_global_options(argv) == ["--profile", "work", "--verbose", "-p=other", "cards", "get", "12", "--json"]


def test_parse_metabase_url_reads_the_entity_from_a_full_url_or_a_path() -> None:
    assert parse_metabase_url("https://metabase.example.com/question/123-sales-by-month") == ("card", 123, None)
    assert parse_metabase_url("/dashboard/45") == ("dashboard", 45, None)
    assert parse_metabase_url("/browse/3/schema/public") == ("database", 3, {"schema": "public"})
    assert parse_metabase_url("/not-a-metabase-page") is None

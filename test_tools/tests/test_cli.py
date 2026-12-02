"""Tests for the CLI module.

Doc generation (`generate doc` / `generate html`) moved out to `jsonui-doc`;
its CLI tests moved with it, to `document_tools/tests/test_test_doc_cli.py`.
What stays here is what `jsonui-test` still owns: `validate`, `generate test
screen|flow`, and `generate description`.
"""

import pytest
import sys
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

# Add package to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from jsonui_test_cli.cli import main


class TestCLIValidate:
    """Tests for validate command."""

    def test_validate_valid_file(self):
        """Test validating a valid file."""
        test_data = {
            "type": "screen",
            "source": {"layout": "test.json"},
            "metadata": {"name": "test"},
            "cases": [
                {"name": "case1", "steps": [{"action": "tap", "id": "btn"}]}
            ]
        }

        with tempfile.NamedTemporaryFile(mode='w', suffix='.test.json', delete=False) as f:
            json.dump(test_data, f)
            temp_path = f.name

        try:
            with patch('sys.argv', ['jsonui-test', 'validate', temp_path]):
                result = main()
                assert result == 0
        finally:
            Path(temp_path).unlink()

    def test_validate_invalid_file(self):
        """Test validating an invalid file."""
        test_data = {
            "type": "screen",
            "source": {"layout": "test.json"},
            "cases": [
                {"name": "case1", "steps": [{"action": "invalid_action"}]}
            ]
        }

        with tempfile.NamedTemporaryFile(mode='w', suffix='.test.json', delete=False) as f:
            json.dump(test_data, f)
            temp_path = f.name

        try:
            with patch('sys.argv', ['jsonui-test', 'validate', temp_path]):
                result = main()
                assert result == 1
        finally:
            Path(temp_path).unlink()

    def test_validate_directory(self):
        """Test validating a directory."""
        with tempfile.TemporaryDirectory() as temp_dir:
            # Create valid test file
            test_data = {
                "type": "screen",
                "source": {"layout": "test.json"},
                "metadata": {"name": "test"},
                "cases": [{"name": "case1", "steps": [{"action": "back"}]}]
            }

            test_file = Path(temp_dir) / "sample.test.json"
            with open(test_file, 'w') as f:
                json.dump(test_data, f)

            with patch('sys.argv', ['jsonui-test', 'validate', temp_dir]):
                result = main()
                assert result == 0

    def test_validate_nonexistent_file(self):
        """Test validating nonexistent file."""
        with patch('sys.argv', ['jsonui-test', 'validate', '/nonexistent/path.test.json']):
            result = main()
            assert result == 1

    def test_validate_verbose(self):
        """Test verbose output."""
        test_data = {
            "type": "screen",
            "source": {"layout": "test.json"},
            "metadata": {"name": "test"},
            "cases": [{"name": "case1", "steps": [{"action": "back"}]}]
        }

        with tempfile.NamedTemporaryFile(mode='w', suffix='.test.json', delete=False) as f:
            json.dump(test_data, f)
            temp_path = f.name

        try:
            with patch('sys.argv', ['jsonui-test', 'validate', '-v', temp_path]):
                result = main()
                assert result == 0
        finally:
            Path(temp_path).unlink()


class TestCLIHelp:
    """Tests for help and version."""

    def test_no_command_shows_help(self):
        """Test no command shows help."""
        with patch('sys.argv', ['jsonui-test']):
            result = main()
            assert result == 0

    def test_version(self):
        """Test version flag."""
        with patch('sys.argv', ['jsonui-test', '--version']):
            with pytest.raises(SystemExit) as exc_info:
                main()
            assert exc_info.value.code == 0


class TestCLIGenerateTestTemplates:
    """Tests for generate test template commands."""

    def test_generate_test_screen(self):
        """Test generating screen test template."""
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "login.test.json"

            with patch('sys.argv', ['jsonui-test', 'generate', 'test', 'screen', 'Login', '--path', str(output_path)]):
                result = main()
                assert result == 0
                assert output_path.exists()

                content = json.loads(output_path.read_text())
                assert content["type"] == "screen"
                assert "Login" in content["metadata"]["name"]

    def test_generate_test_flow(self):
        """Test generating flow test template."""
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "login_flow.test.json"

            with patch('sys.argv', ['jsonui-test', 'generate', 'test', 'flow', 'LoginFlow', '--path', str(output_path)]):
                result = main()
                assert result == 0
                assert output_path.exists()

                content = json.loads(output_path.read_text())
                assert content["type"] == "flow"
                assert "LoginFlow" in content["metadata"]["name"]

    def test_generate_test_with_platform(self):
        """Test generating test template with platform."""
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "test.test.json"

            with patch('sys.argv', ['jsonui-test', 'generate', 'test', 'screen', 'Test', '--path', str(output_path), '-p', 'ios']):
                result = main()
                assert result == 0

                content = json.loads(output_path.read_text())
                assert content["platform"] == "ios"


class TestCLIGenerateDescription:
    """Tests for generate description command."""

    def test_generate_description_screen(self):
        """Test generating description for screen test."""
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "initial_display.json"

            with patch('sys.argv', ['jsonui-test', 'generate', 'description', 'screen', 'Login', 'initial_display', '--path', str(output_path)]):
                result = main()
                assert result == 0
                assert output_path.exists()

                content = json.loads(output_path.read_text())
                assert content["case_name"] == "initial_display"
                assert "summary" in content
                assert "preconditions" in content

    def test_generate_description_flow(self):
        """Test generating description for flow test."""
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "happy_path.json"

            with patch('sys.argv', ['jsonui-test', 'generate', 'description', 'flow', 'LoginFlow', 'happy_path', '--path', str(output_path)]):
                result = main()
                assert result == 0
                assert output_path.exists()

                content = json.loads(output_path.read_text())
                assert content["case_name"] == "happy_path"


class TestCLIValidateFlowTests:
    """Tests for validating flow tests via CLI."""

    def test_validate_valid_flow_test(self, capsys):
        """A flow test that is actually valid validates clean.

        Written as a bare temp file with a dangling `screens/login` reference,
        it passed on the return code while emitting two warnings, so it never
        pinned "valid" — only "not an error". The referenced screen test is
        real here, and the absence of warnings is asserted.

        Inline steps carry `screen`: the drivers' `isInlineStep` requires it,
        so a screen-less action step deserializes but never runs on device.
        """
        screen_test = {
            "type": "screen",
            "source": {"layout": "test.json"},
            "metadata": {"name": "login"},
            "cases": [{"name": "valid_login", "steps": [{"action": "back"}]}]
        }
        flow_test = {
            "type": "flow",
            "metadata": {"name": "login_flow"},
            "steps": [
                {"file": "login", "case": "valid_login"},
                {"screen": "home", "action": "waitFor", "id": "home_screen", "timeout": 5000},
                {"screen": "home", "assert": "visible", "id": "welcome_message"}
            ]
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            screens_dir = Path(temp_dir) / "screens"
            screens_dir.mkdir()
            (screens_dir / "login.test.json").write_text(json.dumps(screen_test))

            flow_path = Path(temp_dir) / "login_flow.test.json"
            flow_path.write_text(json.dumps(flow_test))

            with patch('sys.argv', ['jsonui-test', 'validate', str(flow_path)]):
                result = main()
                assert result == 0

        assert "[WARN]" not in capsys.readouterr().out

    def test_validate_invalid_flow_test(self):
        """Test validating an invalid flow test file."""
        test_data = {
            "type": "flow",
            "metadata": {"name": "bad_flow"},
            "steps": [
                {"file": "", "case": "test"}  # Empty file reference
            ]
        }

        with tempfile.NamedTemporaryFile(mode='w', suffix='.test.json', delete=False) as f:
            json.dump(test_data, f)
            temp_path = f.name

        try:
            with patch('sys.argv', ['jsonui-test', 'validate', temp_path]):
                result = main()
                assert result == 1
        finally:
            Path(temp_path).unlink()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


class TestCLIVerify:
    """`jsonui-test verify` (06 §2.4)."""

    def test_verify_without_an_action_prints_help(self, capsys):
        with patch.object(sys, 'argv', ['jsonui-test', 'verify']):
            assert main() == 0
        assert "run" in capsys.readouterr().out

    @pytest.mark.parametrize("action", ["run", "status", "mutate"])
    def test_verify_action_help(self, action, capsys):
        with patch.object(sys, 'argv', ['jsonui-test', 'verify', action, '--help']):
            with pytest.raises(SystemExit) as e:
                main()
        assert e.value.code == 0
        assert "--platform" in capsys.readouterr().out


class TestCLIVerifyMutate:
    """`jsonui-test verify mutate` (07 §2.1, §2.5)."""

    @pytest.fixture
    def app(self, tmp_path, monkeypatch):
        from tests._verify_native import copy_app
        from tests._verify_project import isolate
        isolate(monkeypatch, tmp_path / "base")
        monkeypatch.setenv("JSONUI_TEST_VERIFY_WORK_DIR", str(tmp_path / "work"))
        root = copy_app(tmp_path / "app")
        monkeypatch.chdir(root)
        return root

    def _run(self, args, capsys):
        with patch.object(sys, 'argv', ['jsonui-test', 'verify', 'mutate', *args]):
            code = main()
        return code, capsys.readouterr()

    @pytest.mark.parametrize("args,message", [
        (["register", "login", "--method", "onSubmit"], "--method needs exactly one screen (not _app)"),
        (["_app", "--method", "onSubmit"], "--method needs exactly one screen (not _app)"),
        (["register", "login", "--target", "PasswordStrength"], "--target needs exactly one screen or _app"),
        (["register", "--method", "onNothing"], "register declares no branch contract 'onNothing'"),
        (["register", "--target", "Nothing"], "register declares no unit contract target 'Nothing'"),
        (["nosuchscreen"], "no screen 'nosuchscreen' under docs/screens/json"),
    ])
    def test_cannot_start(self, app, capsys, args, message):
        code, out = self._run(args, capsys)
        assert code == 2
        assert f"verify mutate: cannot start — {message}" in out.err
        code, out = self._run([*args, "--json"], capsys)
        doc = json.loads(out.out)
        assert code == 2 and doc["error"] == message and doc["pairs"] == [] and doc["exit"] == 2

    def test_a_platform_not_in_the_config(self, app, capsys):
        import json as _json
        cfg = _json.loads((app / "jui.config.json").read_text())
        del cfg["platforms"]["ios"]
        (app / "jui.config.json").write_text(_json.dumps(cfg))
        code, out = self._run(["register", "--platform", "ios"], capsys)
        assert code == 2 and "verify mutate: cannot start — ios is not in jui.config.json platforms" in out.err

    def test_no_run_record_and_dry_run(self, app, capsys, tmp_path):
        code, out = self._run(["register", "--platform", "web", "--dry-run", "--json"], capsys)
        doc = json.loads(out.out)
        assert code == 0
        assert doc["pairs"][0]["state"] == "skipped" and doc["pairs"][0]["reason"] == "no-run-record"
        assert ("verify mutate: register [web] skipped — no run record (run `jsonui-test verify run register "
                "--platform web` first)") in out.err
        assert not (tmp_path / "work").exists()

    def _drop_web_config(self, app):
        cfg = json.loads((app / "jui.config.json").read_text())
        del cfg["test"]["verify"]["web"]
        (app / "jui.config.json").write_text(json.dumps(cfg))

    def test_not_configured_named_and_not_named(self, app, capsys):
        self._drop_web_config(app)
        code, out = self._run(["register", "--platform", "web", "--json"], capsys)
        pair = json.loads(out.out)["pairs"][0]
        assert code == 2 and (pair["state"], pair["reason"], pair["exit"]) == ("failed", "not-configured", 2)
        assert "verify mutate: register [web] failed — test.verify.web is not set in jui.config.json" in out.err
        code, out = self._run(["register", "--json"], capsys)
        web = next(p for p in json.loads(out.out)["pairs"] if p["platform"] == "web")
        assert (web["state"], web["reason"], web["exit"]) == ("skipped", "not-configured", 3)

    def test_bad_budgets(self, app, capsys):
        for flag in ("--budget", "--screen-budget"):
            for value in ("-1", "nan", "inf"):
                code, out = self._run(["register", flag, value], capsys)
                assert code == 2 and f"verify mutate: cannot start — {flag} must be 0 or more" in out.err

    def test_an_unusable_work_directory(self, app, capsys, monkeypatch):
        monkeypatch.setenv("JSONUI_TEST_VERIFY_WORK_DIR", str(app / "work"))
        code, out = self._run(["register", "--platform", "web"], capsys)
        assert code == 2
        assert (f"verify mutate: cannot start — JSONUI_TEST_VERIFY_WORK_DIR {app / 'work'} cannot be used as the "
                "work directory (inside the app or cloneRoot)") in out.err
        assert not (app / "work").exists()


def test_the_no_real_kill_net_covers_cli_tests(no_real_kills):
    """07 §15.4: conftest.py's net is on in a cli module too (main() reaches run_mutate)."""
    import os
    import signal as sg
    from tests._verify_mutate_safety import dead_pid
    with pytest.raises(AssertionError):
        os.kill(dead_pid(), sg.SIGTERM)
    assert len(no_real_kills.refused) == 1
    no_real_kills.refused.clear()

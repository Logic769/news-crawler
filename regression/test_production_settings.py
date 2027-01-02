"""ISSUE-03：APP_ENV=production 时 API 启动 fail-closed（无 NEWS_API_KEY 拒绝启动）。"""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from news_api.app import create_app
from news_api.settings import Settings, validate_production_settings


def _run_lifespan(app: Any) -> bool:
    async def _run() -> bool:
        async with app.router.lifespan_context(app):
            return Path(app.state.settings.db_path).exists()

    return asyncio.run(_run())


class ProductionStartupValidationTests(unittest.TestCase):
    def test_from_env_production_without_key_raises(self) -> None:
        cases: tuple[dict[str, str], ...] = (
            {"APP_ENV": "production"},
            {"APP_ENV": " Production "},
            {"APP_ENV": "production", "NEWS_API_KEY": "   "},
        )
        for env in cases:
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(ValueError) as ctx:
                    Settings.from_env()
                message = str(ctx.exception)
                self.assertIn("APP_ENV=production", message)
                self.assertIn("NEWS_API_KEY", message)

    def test_create_app_production_without_key_fails_before_db_init(self) -> None:
        for app_env in ("production", " Production ", "PRODUCTION"):
            with self.subTest(app_env=app_env), tempfile.TemporaryDirectory() as tmp:
                target_dir = Path(tmp) / "data" / "nested"
                settings = Settings(
                    db_path=str(target_dir / "news.db"),
                    config_path=str(Path(tmp) / "sources.json"),
                    api_key=None,
                    app_env=app_env,
                )
                with self.assertRaises(ValueError) as ctx:
                    create_app(settings)
                self.assertIn("NEWS_API_KEY", str(ctx.exception))
                self.assertFalse(target_dir.exists())

    def test_validate_production_settings_rejects_whitespace_key(self) -> None:
        settings = Settings(api_key="   ", app_env="production")
        with self.assertRaises(ValueError):
            validate_production_settings(settings)

    def test_validate_production_settings_normalizes_direct_app_env(self) -> None:
        for app_env in (" Production ", "PRODUCTION", "\tproduction\n"):
            with self.subTest(app_env=app_env):
                with self.assertRaises(ValueError) as ctx:
                    validate_production_settings(Settings(api_key=None, app_env=app_env))
                self.assertIn("NEWS_API_KEY", str(ctx.exception))
                validate_production_settings(Settings(api_key="test-key", app_env=app_env))

    def test_unknown_app_env_warns_and_is_allowed(self) -> None:
        for app_env in ("prod", " Prod "):
            with self.subTest(app_env=app_env), self.assertLogs(
                "news_api.settings", level="WARNING"
            ) as captured:
                validate_production_settings(Settings(api_key=None, app_env=app_env))
            self.assertTrue(
                any("APP_ENV='prod'" in line for line in captured.output),
                captured.output,
            )
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "APP_ENV": "prod",
                "NEWS_DB": str(Path(tmp) / "data" / "news.db"),
                "NEWS_CONFIG": str(Path(tmp) / "missing-sources.json"),
            }
            with mock.patch.dict(os.environ, env, clear=True), self.assertLogs(
                "news_api.settings", level="WARNING"
            ) as captured:
                settings = Settings.from_env()
                app = create_app(settings)
            self.assertEqual(settings.app_env, "prod")
            self.assertIsNone(settings.api_key)
            self.assertIs(app.state.settings, settings)
            self.assertTrue(
                any("APP_ENV='prod'" in line for line in captured.output),
                captured.output,
            )

    def test_production_with_key_creates_app_and_runs_lifespan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "APP_ENV": " Production ",
                "NEWS_API_KEY": "test-production-key",
                "NEWS_DB": str(root / "data" / "news.db"),
                "NEWS_CONFIG": str(root / "missing-sources.json"),
            }
            with mock.patch.dict(os.environ, env, clear=True):
                settings = Settings.from_env()
            self.assertEqual(settings.app_env, "production")
            self.assertEqual(settings.api_key, "test-production-key")
            app = create_app(settings)
            self.assertIs(app.state.settings, settings)
            self.assertTrue(_run_lifespan(app))
            self.assertTrue((root / "data" / "news.db").exists())

    def test_development_without_key_keeps_legacy_behavior(self) -> None:
        cases: tuple[tuple[dict[str, str], str], ...] = (
            ({}, "development"),
            ({"APP_ENV": "development"}, "development"),
            ({"APP_ENV": ""}, "development"),
            ({"APP_ENV": "test"}, "test"),
        )
        for extra, expected_env in cases:
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as tmp:
                env = {
                    **extra,
                    "NEWS_DB": str(Path(tmp) / "data" / "news.db"),
                    "NEWS_CONFIG": str(Path(tmp) / "missing-sources.json"),
                }
                with mock.patch.dict(os.environ, env, clear=True):
                    settings = Settings.from_env()
                    self.assertEqual(settings.app_env, expected_env)
                    self.assertIsNone(settings.api_key)
                    app = create_app(settings)
                    self.assertIs(app.state.settings, settings)
                    self.assertTrue(_run_lifespan(app))


if __name__ == "__main__":
    unittest.main()

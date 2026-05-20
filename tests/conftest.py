"""
pytest conftest: tüm testlerden paylaşılan fixture'lar.

Bu dosyayı pytest otomatik keşfeder; ayrı import etmene gerek yok.
"""
import os
import sys
from pathlib import Path

import pytest

# backend/ klasörünü import path'ine ekle ki `import aws_tools` çalışsın.
BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))


@pytest.fixture(autouse=True)
def _aws_env(monkeypatch):
    """
    Her testten önce AWS'ye gerçek çağrı gitmediğinden emin olmak için
    sahte credentials enjekte ediyoruz. boto3 env var'ları varsa bunları kullanır,
    moto da yakalar. AWS_PROFILE varsa kaldırıyoruz (makinedeki gerçek profile
    testi kirletmesin).
    """
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-central-1")
    monkeypatch.setenv("AWS_REGION", "eu-central-1")
    monkeypatch.delenv("AWS_PROFILE", raising=False)

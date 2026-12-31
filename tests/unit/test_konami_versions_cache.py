"""KonamiScraperService.get_versions：計算時用快取，不重複連線"""
import pytest

from app.services.konami_scraper import KonamiError
from app.services.konami_scraper_service import KonamiScraperService

VERSION = {"card_number": "RC04-JP009", "rarity_id": "5", "pack_name": "RARITY COLLECTION"}


def _broken(cid):
    raise KonamiError("連不上 Konami 官網")


def test_second_lookup_does_not_connect(tmp_dir, monkeypatch):
    service = KonamiScraperService(cache_dir=str(tmp_dir))
    monkeypatch.setattr(
        service._scraper, "get_versions", lambda cid: [VERSION, {**VERSION, "card_number": ""}]
    )
    assert service.get_versions(12950) == [VERSION]

    monkeypatch.setattr(service._scraper, "get_versions", _broken)
    assert service.get_versions(12950) == [VERSION]


def test_failure_without_cache_is_reported(tmp_dir, monkeypatch):
    service = KonamiScraperService(cache_dir=str(tmp_dir))
    monkeypatch.setattr(service._scraper, "get_versions", _broken)
    with pytest.raises(KonamiError):
        service.get_versions(12950)

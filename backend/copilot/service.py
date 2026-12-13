
import os
from threading import Lock

from redis import Redis

from backend.market.models import MarketError
from .catalog import SymbolCatalog
from .db import CopilotDatabase
from .market import MarketCache
from .sources import AKShareBars, AKShareCatalog, BaostockBars, BarSource, CatalogSource
from .watchlist import Watchlist


class CopilotService:
    def __init__(
        self, database_url: str, redis_url: str, *,
        catalog_source: CatalogSource | None = None, bar_sources: tuple[BarSource, ...] | None = None,
    ):
        self.database = CopilotDatabase(database_url)
        self.redis = Redis.from_url(
            redis_url, decode_responses=True, socket_connect_timeout=5, socket_timeout=5,
        )
        self.catalog = SymbolCatalog(self.database, self.redis, catalog_source or AKShareCatalog())
        self.market = MarketCache(
            self.database, self.redis, bar_sources if bar_sources is not None else (AKShareBars(), BaostockBars()),
        )
        self.watchlist = Watchlist(self.database, self.catalog, self.market)
        self._initialize = Lock()
        self._ready = False

    @classmethod
    def from_environment(cls):
        database_url, redis_url = os.getenv("DATABASE_URL"), os.getenv("REDIS_URL")
        return cls(database_url, redis_url) if database_url and redis_url else None

    def ready(self):
        with self._initialize:
            if not self._ready:
                self.database.migrate()
                self.catalog.seed()
                self._ready = True
        return self

    def close(self):
        self.redis.close()


def main():
    service = CopilotService.from_environment()
    if service is None:
        raise SystemExit("Set DATABASE_URL and REDIS_URL before refreshing the security catalogue.")
    try:
        count = service.ready().catalog.refresh(force=True)
        print(f"Refreshed {count} securities")
    except MarketError as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        service.close()


if __name__ == "__main__":
    main()

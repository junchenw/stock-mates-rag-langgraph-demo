from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

from stock_mates.data.schemas import ProviderResult


class BaseProvider(ABC):
    name: str
    enabled: bool = True

    @abstractmethod
    def fetch(self, symbols: Sequence[str]) -> ProviderResult:
        raise NotImplementedError

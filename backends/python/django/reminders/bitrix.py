"""Thin helpers over b24pysdk for paginated lists and batches."""

from typing import Any, Dict, Iterable, Iterator, List, Mapping, Tuple

from bitrix_auth.models import Bitrix24Account

__all__ = [
    "BATCH_SIZE",
    "call",
    "call_batch",
    "list_all",
]

BATCH_SIZE = 50  # Bitrix24 batch limit


def call(account: Bitrix24Account, method: str, params: Dict[str, Any] | None = None) -> Any:
    """Call one REST method and return its `result`."""
    return account.call_method(method, params or {})["result"]


def list_all(account: Bitrix24Account, method: str, params: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    """Iterate over every item of a `*.list` method, following `next`."""
    start = 0

    while True:
        response = account.call_method(method, {**params, "start": start})
        result = response.get("result") or []

        # some list methods wrap rows, e.g. {"items": [...]}
        if isinstance(result, dict):
            result = next((value for value in result.values() if isinstance(value, list)), [])

        yield from result

        if "next" not in response:
            return

        start = response["next"]


def call_batch(account: Bitrix24Account, requests: Mapping[str, Tuple[str, Dict[str, Any]]]) -> Dict[str, Any]:
    """Run any number of requests in batches of 50; return {key: result}, errors as {key: None}."""
    results: Dict[str, Any] = {}
    items: List[Tuple[str, Tuple[str, Dict[str, Any]]]] = list(requests.items())

    for chunk in _chunks(items, BATCH_SIZE):
        response = account.call_batch(dict(chunk), halt=False, ignore_size_limit=True)
        batch_result = response["result"]
        chunk_results = batch_result.get("result") or {}

        for key, _ in chunk:
            results[key] = chunk_results.get(key) if isinstance(chunk_results, dict) else None

    return results


def _chunks(items: List[Any], size: int) -> Iterable[List[Any]]:
    for index in range(0, len(items), size):
        yield items[index:index + size]

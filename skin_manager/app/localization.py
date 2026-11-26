"""Keep the dedicated hero-name Mod's entries out of the older DLC translation."""

from struct import Struct, unpack_from


DLC_TRANSLATION = "localization/1182018042_schinese.loc"
FEMININE_NAMES = "localization/2799235099_schinese.loc2"
_BUCKET_COUNT = 512
_BUCKET = Struct("<II")
_ENTRY = Struct("<III")


def _string_hash(identifier: str) -> int:
    value = 0
    for byte in identifier.encode("ascii"):
        value = (53 * value + byte) & 0xFFFFFFFF
    return value


def _read_buckets(data: bytes, header_size: int):
    """Read the sorted string index shared by the two compiled formats."""
    table_start = header_size + _BUCKET_COUNT * _BUCKET.size
    if len(data) < table_start:
        raise ValueError("本地化文件的索引头不完整")
    table_end, strings_start = unpack_from("<II", data)
    if not table_start <= table_end <= strings_start < len(data):
        raise ValueError("本地化文件的索引范围无效")

    last_end = table_start
    for bucket in range(_BUCKET_COUNT):
        index = header_size + bucket * _BUCKET.size
        start, count = _BUCKET.unpack_from(data, index)
        if not count:
            continue
        end = start + count * _ENTRY.size
        if start < last_end or end > table_end:
            raise ValueError("本地化文件的分桶范围无效")
        entries = list(_ENTRY.iter_unpack(memoryview(data)[start:end]))
        previous = -1
        for key, _, _ in entries:
            if key >> 23 != bucket or key <= previous:
                raise ValueError("本地化文件的条目顺序无效")
            previous = key
        last_end = end
        yield index, start, end, entries


def remove_overlapping_hero_names(legacy: bytes, names: bytes) -> tuple[bytes, int]:
    """Remove only hero-name keys present in both A (4) and A (9)."""
    valid_keys = {_string_hash(f"hero_name_{index}") for index in range(559)}
    valid_keys.update(_string_hash(f"hero_name_{name}") for name in ("reynauld", "dismas"))
    overrides = {
        key
        for _, _, _, entries in _read_buckets(names, 12)
        for key, _, variation_count in entries
        if variation_count and key in valid_keys
    }
    if not overrides:
        raise ValueError("姓名文件中没有可识别的覆盖条目")

    updated = bytearray(legacy)
    removed = 0
    for index, start, end, entries in _read_buckets(legacy, 8):
        remaining = [entry for entry in entries if entry[0] not in overrides]
        if len(remaining) == len(entries):
            continue
        _BUCKET.pack_into(updated, index, start, len(remaining))
        kept = b"".join(_ENTRY.pack(*entry) for entry in remaining)
        # Preserve all offsets and payloads. The game only searches the
        # remaining entries indicated by the bucket count.
        updated[start:end] = kept.ljust(end - start, b"\0")
        removed += len(entries) - len(remaining)
    return bytes(updated), removed

import itertools
import pathlib

import pytest


portion_files = pytest.StashKey[list]()


def pytest_addoption(parser):
    group = parser.getgroup("portion")
    group.addoption(
        "--portion",
        action="store",
        help='Select a part of all the collected tests in the form "i/n" or "start:end"',
    )
    group.addoption(
        "--portion-files",
        action="store_true",
        default=False,
        help="Portion the discovered files instead of individual tests to accelerate collection.",
    )
    group.addoption(
        "--portion-functions",
        action="store_true",
        default=False,
        help="When portioning, split within each test function so each function contributes proportionally to the selected set.",
    )


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--portion-files") and config.getoption("--portion-functions"):
        raise pytest.UsageError(
            "Cannot use --portion-files and --portion-functions together; choose one."
        )


def slice_fraction(sequence, i, n):
    """
    Split a sequence in `n` slices and then return the i-th (1-indexed).
    The last slice will be longer if the sequence can't be splitted even-sized or
    n is greater than the sequence's size.
    """
    per_slice = len(sequence) // n
    start = (i - 1) * per_slice
    stop = i * per_slice if i != n else None
    return sequence[start:stop]


def slice_percentage_range(sequence, start, end):
    """
    return the slice range between coefficient `start` and `end`
    where start and end represents fractions between 0 and 1.

    Corner elements may be repeated in consecutive slices.
    """
    total = len(sequence)
    return slice(int(round(total * start)), int(total * end) + 1)


def _item_base_key(item: pytest.Item) -> str:
    """Return the test identity without parametrize part, e.g. 'file.py::test_gemm'."""
    nodeid = item.nodeid
    return nodeid.split("[", 1)[0] if "[" in nodeid else nodeid


def pytest_sessionstart(session: pytest.Session) -> None:
    config = session.config
    if not config.getoption("--portion-files"):
        return

    portion_raw = config.getoption("--portion")
    if not portion_raw:
        return

    # 1. Gather all potential test files (matching pytest's default patterns)
    # We look in the arguments passed to pytest (e.g., 'pytest tests/')
    search_dirs = session.config.args or ["."]
    all_files = []
    for root in search_dirs:
        # Standard pytest discovery patterns for files
        all_files.extend(pathlib.Path(root).rglob("test_*.py"))
        all_files.extend(pathlib.Path(root).rglob("*_test.py"))

    # 2. Sort to ensure consistency across different workers/environments
    all_files = sorted(list(set(all_files)))

    # 3. Apply slicing logic
    try:
        if "/" in portion_raw:
            i, n = map(int, portion_raw.split("/"))
            selected_files = slice_fraction(all_files, i, n)
        elif ":" in portion_raw:
            start, end = map(float, portion_raw.split(":"))
            s = slice_percentage_range(all_files, start, end)
            selected_files = all_files[s]
        else:
            selected_files = all_files
    except (ValueError, IndexError):
        selected_files = all_files

    # 4. Store the "Allowed" list in the stash
    config.stash[portion_files] = [f.resolve() for f in selected_files]


def pytest_ignore_collect(collection_path: pathlib.Path, config: pytest.Config):
    allowed_files = config.stash.get(portion_files, None)
    if not allowed_files:
        return None

    portion_raw = config.getoption("--portion")
    if not portion_raw:
        return None

    resolved_path = collection_path.resolve()
    # 1. If it's a file, it must be in our allowed list
    if resolved_path.is_file():
        # Only apply ignore logic to python files to avoid ignoring conftest/ini
        if resolved_path.suffix == ".py":
            return resolved_path not in allowed_files
        return None

    # 2. If it's a directory, only allow it if it's a parent of an allowed file
    if resolved_path.is_dir():
        # Check if any allowed file starts with this directory path
        is_parent_of_allowed = any(
            allowed_file.as_posix().startswith(resolved_path.as_posix())
            for allowed_file in allowed_files
        )
        # Return True to IGNORE if it's NOT a parent of any allowed file
        return not is_parent_of_allowed


def _slice_fraction_per_function(
    sequence, i, n, group_index: int = 0, small_offset: int | None = None
):
    """
    Split a sequence in n portions for function-level slicing.
    When total < n: if small_offset is set, treat this group as part of a global
    "small groups" list and assign portion (small_offset + k) % n + 1 (round-robin
    across all small groups). When total >= n, use same ranges as slice_fraction.
    """
    total = len(sequence)
    if total == 0:
        return type(sequence)()
    per_slice = total // n
    if not per_slice:
        # Fewer items than n: use global small_offset so all small groups are
        # concatenated and assigned to portions 1..n in round-robin order
        base = small_offset if small_offset is not None else group_index
        result = type(sequence)(
            sequence[k] for k in range(total) if ((base + k) % n) + 1 == i
        )
        return result
    return slice_fraction(sequence, i, n)


def _collection_key(item: pytest.Item):
    """Use source and parameter declaration order, even if a plugin shuffled items."""
    path, line, _ = item.location
    callspec = getattr(item, "callspec", None)
    indices = tuple(callspec.indices.values()) if callspec else ()
    return path, line or 0, _item_base_key(item), indices, item.nodeid


def _portion_items(
    items,
    portion: str,
    per_function: bool = False,
    group_index: int = 0,
    small_offset: int | None = None,
):
    """Apply portion string to a list of items; returns (selected, deselected).
    When per_function and len(items) < n, use small_offset for global round-robin
    across all small groups."""
    collected = items
    items = sorted(items, key=_collection_key)
    deselected = []
    if "/" in portion:
        i, n = [int(x) for x in portion.split("/")]
        if per_function and len(items) < n:
            selected = _slice_fraction_per_function(
                items, i, n, group_index, small_offset
            )
            for range_number in range(1, n + 1):
                if range_number != i:
                    deselected.extend(
                        _slice_fraction_per_function(
                            items, range_number, n, group_index, small_offset
                        )
                    )
        else:
            selected = slice_fraction(items, i, n)
            for range_number in range(1, n + 1):
                if range_number != i:
                    deselected.extend(slice_fraction(items, range_number, n))
    else:  # ":" in portion
        start, end = [float(x) for x in portion.split(":")]
        slice_selected = slice_percentage_range(items, start, end)
        selected = items[slice_selected]
        deselected.extend(items[: slice_selected.start])
        deselected.extend(items[slice_selected.stop :])
    # Only partition membership needs to be stable. Keep the requested run order.
    selected_set = set(selected)
    return [item for item in collected if item in selected_set], deselected


def pytest_collection_modifyitems(config, items):
    # Do not ignore tests if we already ignored the files
    if config.getoption("--portion-files"):
        return None

    try:
        portion = config.getoption("portion") or config.getini("portion")
    except ValueError:
        portion = None

    if not portion:
        return

    if config.getoption("--portion-functions"):
        # Group by base test identity (e.g. test_compare1 vs test_compare2)
        groups = {}
        for item in items:
            key = _item_base_key(item)
            groups.setdefault(key, []).append(item)
        n_portions = (
            int(portion.split("/")[1]) if (portion and "/" in portion) else None
        )
        # All groups with len < n: assign items globally in round-robin 1,2,...,n
        sorted_keys = sorted(groups.keys())
        lengths = [len(groups[k]) for k in sorted_keys]
        is_small = [n_portions and L < n_portions for L in lengths]
        small_lengths = [L for L, s in zip(lengths, is_small) if s]
        cumsum = [0] + list(itertools.accumulate(small_lengths))
        num_small_before = list(
            itertools.accumulate([1 if s else 0 for s in is_small], initial=0)
        )[:-1]
        small_offsets = {
            key: cumsum[num_small_before[i]] if is_small[i] else None
            for i, key in enumerate(sorted_keys)
        }
        # Assign items to portions
        selected = []
        deselected = []
        for group_index, key in enumerate(sorted_keys):
            group_items = groups[key]
            sel, des = _portion_items(
                group_items,
                portion,
                per_function=True,
                group_index=group_index,
                small_offset=small_offsets.get(key),
            )
            selected.extend(sel)
            deselected.extend(des)
        items[:] = selected
        config.hook.pytest_deselected(items=deselected)
        return

    selected, deselected = _portion_items(items, portion)
    items[:] = selected
    config.hook.pytest_deselected(items=deselected)

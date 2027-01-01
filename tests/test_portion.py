# -*- coding: utf-8 -*-
import pytest

from pytest_portion import slice_fraction, slice_percentage_range


@pytest.mark.parametrize(
    "args, expected",
    [
        (("abc", 1, 7), ""),
        (("abc", 7, 7), "abc"),
        (("abc", 1, 1), "abc"),
        (("abcdefghi", 1, 2), "abcd"),
        (("abcdefghi", 2, 2), "efghi"),
        (("abcdefghi", 1, 3), "abc"),
        (("abcdefghi", 2, 3), "def"),
        (("abcdefghi", 3, 3), "ghi"),
        ((list("abcdefghijk"), 5, 5), ["i", "j", "k"]),
    ],
)
def test_slice_fraction(args, expected):
    assert slice_fraction(*args) == expected


@pytest.mark.parametrize(
    "seq, args, expected",
    [
        ("abc", (0, 0.333), "a"),
        ("abc", (0.333, 0.666), "b"),
        ("abc", (0.666, 1), "c"),
        ("abc", (0, 1), "abc"),  # all
        ("abcd", (0, 0.499), "ab"),
        ("abcd", (0.5, 1), "cd"),
        ("abcde", (0, 0.5), "abc"),  # c is repeated
        ("abcde", (0.5, 1), "cde"),
        ("abcdefghijk", (0, 0.5), "abcdef"),
        ("abcdefghijk", (0.5, 1), "ghijk"),
    ],
)
def test_slice_percentage(seq, args, expected):
    assert seq[slice_percentage_range(seq, *args)] == expected


@pytest.mark.parametrize(
    "portion, selected, expected",
    [
        ("1/3", ["Messi"], "1 passed, 3 deselected"),
        ("2/3", ["Ronaldo"], "1 passed, 3 deselected"),
        ("3/3", ["Riquelme", "Gaitan"], "2 passed, 2 deselected"),
        ("0:0.24", ["Messi"], "1 passed, 3 deselected"),
        ("0.25:0.49", ["Ronaldo"], "1 passed, 3 deselected"),
        ("0.5:1", ["Riquelme", "Gaitan"], "2 passed, 2 deselected"),
    ],
)
def test_select_fraction(testdir, portion, selected, expected):
    """Make sure that our plugin works."""

    testdir.makepyfile(
        """
        import pytest

        # 4 tests in total
        @pytest.mark.parametrize("name", ["Messi", "Ronaldo", "Riquelme", "Gaitan",])
        def test_dummy(name):
            return name != "Maradona"

        """
    )
    result = testdir.runpytest("-v", "--portion", portion)
    for player in selected:
        result.stdout.fnmatch_lines(f"*{player}*")
    assert expected in result.outlines[-1]


@pytest.mark.parametrize("mode", [(), ("--portion-functions",)])
def test_reordered_fixture_portions(pytester, mode):
    pytester.makeconftest("""
        import pytest

        @pytest.hookimpl(tryfirst=True)
        def pytest_collection_modifyitems(config, items):
            if config.getoption("portion") == "1/2":
                items.reverse()
    """)
    pytester.makepyfile("""
        import pytest

        @pytest.fixture(params=["red", "blue", "green", "orange"])
        def color(request):
            return request.param

        def test_color(color):
            pass
    """)

    for portion, expected in [("1/2", ["blue", "red"]), ("2/2", ["green", "orange"])]:
        result = pytester.runpytest("-v", "--portion", portion, *mode)
        result.assert_outcomes(passed=2, deselected=2)
        result.stdout.fnmatch_lines(
            [f"*test_color[[]{color}] PASSED*" for color in expected]
        )


def test_fixture_portions_preserve_interleaved_functions(pytester):
    pytester.makeconftest("""
        import pytest

        @pytest.hookimpl(tryfirst=True)
        def pytest_collection_modifyitems(items):
            # Collect b[1], a[1], b[0], a[0] instead of grouping by function.
            items[:] = [items[3], items[1], items[2], items[0]]
    """)
    pytester.makepyfile("""
        import pytest

        @pytest.mark.parametrize("i", [0, 1])
        def test_a(i):
            pass

        @pytest.mark.parametrize("i", [0, 1])
        def test_b(i):
            pass
    """)

    for portion, index in [("1/2", 0), ("2/2", 1)]:
        result = pytester.runpytest("-v", "--portion", portion, "--portion-functions")
        result.assert_outcomes(passed=2, deselected=2)
        result.stdout.fnmatch_lines(
            [f"*test_b[[]{index}] PASSED*", f"*test_a[[]{index}] PASSED*"]
        )


def test_fixture_portions_include_the_entire_remainder():
    # Five parameter cases split three ways should contribute 1, 1 and 3 cases.
    cases = list(range(5))
    assert [slice_fraction(cases, i, 3) for i in (1, 2, 3)] == [[0], [1], [2, 3, 4]]


def test_portion_files_and_functions_mutually_exclusive(pytester):
    """--portion-files and --portion-functions cannot be used together."""
    pytester.makepyfile("def test_foo(): pass")
    result = pytester.runpytest(
        "--portion", "1/2", "--portion-files", "--portion-functions"
    )
    assert result.ret != 0
    combined = result.stdout.str() + result.stderr.str()
    assert "Cannot use --portion-files and --portion-functions together" in combined


def test_portion_files(pytester):
    files = {}
    for i in range(10):
        files[f"test_{i}"] = f"""
            def test_{i}1():
                assert True

            def test_{i}2():
                assert True
        """

    pytester.makepyfile(**files)
    result = pytester.runpytest("--portion", "1/2", "--portion-files")

    assert "collected 10 items" in result.outlines, (
        "We expect to collect 10 items because we want to collect the 5 of 10 files and each file has 2 tests. "
        "5 * 2 = 10 tests"
    )


@pytest.mark.parametrize("portion", ["1/2", "2/2"])
def test_portion_functions_large_groups(testdir, portion):
    """With --portion-functions, each test function gets portioned separately so 1/2 gives half from test_compare1 and half from test_compare2."""
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.parametrize("x", [1, 2, 3, 4])
        def test_compare1(x):
            assert x >= 1

        @pytest.mark.parametrize("x", [10, 20, 30, 40, 50])
        def test_compare2(x):
            assert x >= 10
        """
    )
    # 1/2: should get 2 test_gemm + 2 test_gemm_schedule = 4 items
    result = testdir.runpytest("-v", "--portion", portion, "--portion-functions")
    result.stdout.fnmatch_lines("*collected 9 items*")
    # First portion: first half of test_gemm (2) and first half of test_gemm_schedule (2)
    out = result.stdout.str()
    if portion == "1/2":
        assert "test_compare1[1]" in out and "test_compare1[2]" in out
        assert "test_compare2[10]" in out and "test_compare2[20]" in out
        assert "4 passed" in result.outlines[-1]
        assert "5 deselected" in result.outlines[-1]
    else:
        assert "test_compare1[3]" in out and "test_compare1[4]" in out
        assert (
            "test_compare2[30]" in out
            and "test_compare2[40]" in out
            and "test_compare2[50]" in out
        )
        assert "5 passed" in result.outlines[-1]
        assert "4 deselected" in result.outlines[-1]


@pytest.mark.parametrize("portion", ["1/2", "2/2"])
def test_portion_functions_single_case_each(testdir, portion):
    """With --portion-functions, each function contributes proportionally: 3 functions
    with 1 case each and 2 portions → portion 1 gets 2 (test_a, test_c), portion 2 gets 1 (test_b)."""
    testdir.makepyfile(
        """
        import pytest

        def test_a():
            assert True

        def test_b():
            assert True

        def test_c():
            assert True
        """
    )
    result = testdir.runpytest("-v", "--portion", portion, "--portion-functions")
    result.stdout.fnmatch_lines("*collected 3 items*")
    out = result.stdout.str()
    if portion == "1/2":
        assert "test_a" in out and "test_c" in out
        assert "2 passed" in result.outlines[-1]
        assert "1 deselected" in result.outlines[-1]
    else:
        assert "test_b" in out
        assert "1 passed" in result.outlines[-1]
        assert "2 deselected" in result.outlines[-1]


@pytest.mark.parametrize("portion", ["1/3", "2/3", "3/3"])
def test_portion_functions_three_portions(testdir, portion):
    """With --portion-functions, 3 functions (test_a 2, test_b 2, test_c 3), 3 portions:
    small groups (len<n) as a whole round-robin 1,2,3 → 1/3: a1,b4,c5; 2/3: a2,c6; 3/3: b3,c7."""
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.parametrize("x", [1, 2])
        def test_a(x):
            assert True

        @pytest.mark.parametrize("x", [3, 4])
        def test_b(x):
            assert True

        @pytest.mark.parametrize("x", [5, 6, 7])
        def test_c(x):
            assert True
        """
    )
    result = testdir.runpytest("-v", "--portion", portion, "--portion-functions")
    result.stdout.fnmatch_lines("*collected 7 items*")
    out = result.stdout.str()
    if portion == "1/3":
        assert "test_a[1]" in out and "test_b[4]" in out and "test_c[5]" in out
        assert "3 passed" in result.outlines[-1]
        assert "4 deselected" in result.outlines[-1]
    elif portion == "2/3":
        assert "test_a[2]" in out and "test_c[6]" in out
        assert "2 passed" in result.outlines[-1]
        assert "5 deselected" in result.outlines[-1]
    else:
        assert "test_b[3]" in out and "test_c[7]" in out
        assert "2 passed" in result.outlines[-1]
        assert "5 deselected" in result.outlines[-1]


@pytest.mark.parametrize("portion", ["1/4", "2/4", "3/4", "4/4"])
def test_portion_functions_four_portions(testdir, portion):
    """With --portion-functions, 3 functions (test_a 2, test_b 2, test_c 4), 4 portions:
    small groups round-robin 1..4 → 1/4: a1,c5; 2/4: a2,c6; 3/4: b3,c7; 4/4: b4,c8."""
    testdir.makepyfile(
        """
        import pytest

        @pytest.mark.parametrize("x", [1, 2])
        def test_a(x):
            assert True

        @pytest.mark.parametrize("x", [3, 4])
        def test_b(x):
            assert True

        @pytest.mark.parametrize("x", [5, 6, 7, 8])
        def test_c(x):
            assert True
        """
    )
    result = testdir.runpytest("-v", "--portion", portion, "--portion-functions")
    result.stdout.fnmatch_lines("*collected 8 items*")
    out = result.stdout.str()
    if portion == "1/4":
        assert "test_a[1]" in out and "test_c[5]" in out
        assert "2 passed" in result.outlines[-1]
        assert "6 deselected" in result.outlines[-1]
    elif portion == "2/4":
        assert "test_a[2]" in out and "test_c[6]" in out
        assert "2 passed" in result.outlines[-1]
        assert "6 deselected" in result.outlines[-1]
    elif portion == "3/4":
        assert "test_b[3]" in out and "test_c[7]" in out
        assert "2 passed" in result.outlines[-1]
        assert "6 deselected" in result.outlines[-1]
    else:
        assert "test_b[4]" in out and "test_c[8]" in out
        assert "2 passed" in result.outlines[-1]
        assert "6 deselected" in result.outlines[-1]


def test_portion_files_run_all_tests(pytester):
    files = {
        # This should run in the first portion
        "test_1": """
            def test_1():
                assert True
        """,
        # This should run in the second (and latest) portion
        "test_2": """
            def test_2_1():
                assert True
            def test_2_2():
                assert True
        """,
        "test_3": """
            def test_3():
                assert True
        """,
    }

    pytester.makepyfile(**files)

    result = pytester.runpytest("--portion", "1/2", "--portion-files", "-v")
    result.stdout.fnmatch_lines("collecting ... collected 1 item")
    result.stdout.fnmatch_lines("test_1.py::test_1 PASSED*")

    result = pytester.runpytest("--portion", "2/2", "--portion-files", "-v")
    result.stdout.fnmatch_lines("collecting ... collected 3 items")
    result.stdout.fnmatch_lines("test_2.py::test_2_1 PASSED*")
    result.stdout.fnmatch_lines("test_2.py::test_2_2 PASSED*")
    result.stdout.fnmatch_lines("test_3.py::test_3 PASSED*")

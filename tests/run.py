"""A tesztek futtatása az Önellenőrzés ablaknak: tesztenként egy JSON-sor a kimeneten.

    python3 -m tests.run

Sorok: {"total": n}, tesztenként {"name", "test", "ok", "error"}, a végén {"done": true}.
"""

import json
import sys
import unittest


def _emit(**data) -> None:
    print(json.dumps(data, ensure_ascii=True), flush=True)


class _Result(unittest.TestResult):
    def startTest(self, test) -> None:  # noqa: N802
        super().startTest(test)
        self._errors_before = len(self.errors) + len(self.failures)

    def stopTest(self, test) -> None:  # noqa: N802
        super().stopTest(test)
        bad = (self.failures + self.errors)[:]
        ok = len(bad) == self._errors_before
        text = "\n".join(trace for case, trace in bad if case is test or getattr(case, "test_case", None) is test)
        _emit(name=test.shortDescription() or "", test=test.id().removeprefix("tests."), ok=ok, error="" if ok else text)

    def addError(self, test, err) -> None:  # noqa: N802
        super().addError(test, err)
        if not isinstance(test, unittest.TestCase):  # pl. setUpClass: ehhez nem jön stopTest
            _emit(name="", test=str(test), ok=False, error=self.errors[-1][1])


def main() -> int:
    suite = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
    _emit(total=suite.countTestCases())
    result = _Result()
    suite.run(result)
    _emit(done=True)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())

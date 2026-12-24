import runpy
import unittest
from collections import Counter
from pathlib import Path


patcher = runpy.run_path(str(Path(__file__).with_name("patch-remote-control.py")))


def substitute(source):
    counts = Counter()
    for label, pattern, replacement, _ in patcher["ALL_RULES"]:
        source, counts[label] = patcher["padded_substitute"](source, pattern, replacement)
    return source, counts


class RendererRulesTest(unittest.TestCase):
    discovery = b'let result=readGate("1042620455")||loading,next=result;'
    helper = (
        b'function f({remoteControlConnectionsState:$state,slingshotEnabled:n})'
        b'{return n&&($state?.available??!0)&&$state?.accessRequired!==!0}'
    )
    common = discovery + helper * 6
    shared = b'(ready||0)&&!read(scope,flags.K0)&&tabs.push("access-other-devices")'
    legacy_tab = b'tN=(0,B.Zj)(eI.K0)'
    legacy_search = b's&&!e(c.P,f)&&o.push(x("access-other-devices",t))'

    def test_shared_list_and_renamed_bindings(self):
        source = b';'.join((self.common, self.shared, self.shared))
        patched, counts = substitute(source)
        patcher["validate_counts"](counts)
        self.assertEqual(len(source), len(patched))
        self.assertIn(b'result=!0', patched)
        self.assertEqual(patched.count(b'return ($state?.available??!0)&&$state?.accessRequired!==!0'), 6)
        self.assertEqual(patched.count(b'(ready||0)&&tabs.push("access-other-devices")'), 2)

    def test_shared_list_short_flag(self):
        short = self.shared.replace(b'flags.K0', b'flags.K')
        source = b';'.join((self.common, short, short))
        patched, counts = substitute(source)
        patcher["validate_counts"](counts)
        self.assertEqual(len(source), len(patched))
        self.assertEqual(patched.count(b'(ready||0)&&tabs.push("access-other-devices")'), 2)

    def test_shared_helper_and_three_tab_lists(self):
        tab = b'(s||0)&&!t(o,u.K)&&l.push("access-other-devices")'
        source = b';'.join((self.discovery, self.helper, tab, tab, tab))
        patched, counts = substitute(source)
        patcher["validate_counts"](counts)
        self.assertEqual(len(source), len(patched))
        self.assertIn(b'return ($state?.available??!0)&&$state?.accessRequired!==!0', patched)
        self.assertEqual(patched.count(b'(s||0)&&l.push("access-other-devices")'), 3)

    def test_shared_helper_requires_complete_layout(self):
        for helpers, tabs in ((1, 2), (1, 4), (0, 3), (2, 3)):
            source = self.discovery + self.helper * helpers + (self.shared + b';') * tabs
            with self.subTest(helpers=helpers, tabs=tabs), self.assertRaises(ValueError):
                patcher["validate_counts"](substitute(source)[1])

    def test_legacy_layout(self):
        source = b';'.join((self.common, self.legacy_tab, self.legacy_search, self.legacy_search))
        patched, counts = substitute(source)
        patcher["validate_counts"](counts)
        self.assertIn(b'tN=!1', patched)
        self.assertEqual(patched.count(b's&&o.push(x("access-other-devices",t))'), 2)

    def test_partial_duplicate_and_mixed_layouts_fail(self):
        for tabs in ((self.shared,), (self.shared,) * 3, (self.shared, self.shared, self.legacy_tab)):
            with self.subTest(tabs=tabs), self.assertRaises(ValueError):
                patcher["validate_counts"](substitute(b';'.join((self.common, *tabs)))[1])

    def test_unrelated_guards_are_preserved(self):
        for source in (
            self.common.split(b';')[1].replace(b'return n&&', b'return authorized&&'),
            self.shared.replace(b'flags.K0', b'flags.K1'),
            self.shared.replace(b'access-other-devices', b'ssh'),
        ):
            self.assertEqual(substitute(source)[0], source)


if __name__ == "__main__":
    unittest.main()

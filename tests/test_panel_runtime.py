"""Synthetic local process metadata only. No Windows or network calls."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from panel_runtime import snapshot


class PanelRuntimeTests(unittest.TestCase):
    script = 'fixture directory [a]=b/lanya-panel-server.py'

    def row(self, pid, tail='', flag='-B', script=None):
        command = f'"python.exe" {flag} "{script or self.script}"{tail}'
        return '\0'.join(['Name=python.exe', 'CommandLine=' + command, 'ExecutablePath=fixture',
                          'ProcessId=' + str(pid), 'WorkingSetSize=10000'])

    def run_probe(self, extra='', *, rows=None, ipv6=(), api=19389):
        def query(sql):
            self.assertIn('lanya-panel-server.py', sql)
            return rows if rows is not None else self.row(61, flag='') + '\0\0' + self.row(62, ' --port 19388') + extra

        def listeners(family, owner_ports):
            self.assertEqual(owner_ports, {19388, 19389})
            return {(19389, 61), (19388, 62)} if family == 2 else ipv6

        return snapshot(api, 19388, self.script, query, listeners)

    def test_only_exact_scripts_and_ports_return_with_no_command_or_path(self):
        extra = [self.row(63, flag='-b'), self.row(64, ' --port 17000'),
                 self.row(65, script='other/lanya-panel-server.py'), self.row(66, ' extra')]
        result = self.run_probe(''.join('\0\0' + row for row in extra), ipv6={(19389, 61)})
        self.assertEqual(result['listeners'], [{'port': 19388, 'pid': 62}, {'port': 19389, 'pid': 61}])
        self.assertEqual([item['pid'] for item in result['processes']], [61, 62])
        for forbidden in ('fixture', 'CommandLine', 'ExecutablePath', 'python', 'server.py'):
            self.assertNotIn(forbidden, json.dumps(result))

    def test_incomplete_wrong_owner_or_duplicate_falls_back(self):
        for kw in ({'ipv6': None}, {'ipv6': {(19389, 100)}}, {'rows': ''}, {'rows': self.row(61)},
                   {'extra': '\0\0' + self.row(63)}, {'extra': '\0Name=duplicate'},
                   {'extra': '\0\0not a row'}, {'api': 19388}, {'api': 0}, {'api': 65536}):
            with self.subTest(**kw), self.assertRaises(ValueError):
                self.run_probe(**kw)


if __name__ == '__main__':
    unittest.main()

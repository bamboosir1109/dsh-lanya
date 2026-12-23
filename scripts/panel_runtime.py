"""Fast read-only ownership check for the two configured Windows panel ports.

Only positive, unique matches are useful. The supervisor independently checks
each listener's HTTP identity. Older Python or incomplete WMI results fall
back to the regular supervisor inspection, never to an empty port list.
"""
import json
from pathlib import Path
import re
import sys

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from main_agent_watch import listener_table

QUERY = ("SELECT Name,ProcessId,WorkingSetSize,CommandLine,ExecutablePath FROM Win32_Process "
         "WHERE (Name='python.exe' OR Name='pythonw.exe' OR Name='python' OR Name='pythonw') "
         "AND CommandLine LIKE '%lanya-panel-server.py%'")


def require(condition):
    if not condition:
        raise ValueError('unconfirmed_panel_owner')


def snapshot(api, works, script, query, listeners=listener_table):
    ports = {api, works}
    require(len(ports) == 2 and all(type(p) is int and 0 < p < 65536 for p in ports))
    escaped = re.escape(str(script))
    pattern = re.compile(r'(?:"[^"]+"|[^\s"]+)(?:\s+(?-i:-B))?\s+(?:"' + escaped + '"|' + escaped +
                         r')(?:\s+--port\s+([1-9][0-9]*))?\s*', re.IGNORECASE)
    # The Windows Python helper returns rows separated by two nulls and
    # key=value fields separated by one. Never return commands or paths.
    raw = query(QUERY)
    require(isinstance(raw, str) and 0 < len(raw) <= 65536)
    processes = []
    for row in raw.rstrip('\0').split('\0\0'):
        fields = {}
        for pair in row.split('\0'):
            key, sep, value = pair.partition('=')
            require(sep and key not in fields)
            fields[key] = value
        require(re.fullmatch(r'pythonw?(?:\.exe)?', fields['Name'], re.I) and fields['ExecutablePath'])
        match = pattern.fullmatch(fields['CommandLine'])
        if not match:
            continue
        port = int(match[1]) if match[1] else api
        if port not in ports:
            continue
        pid = int(fields['ProcessId'])
        ws = int(fields['WorkingSetSize'])
        require(0 < pid <= 0xffffffff and 0 <= ws <= 2**53 - 1)
        processes.append(dict(port=port, pid=pid, ws=ws))
    require(len(processes) == 2 and {p['port'] for p in processes} == ports
            and len({p['pid'] for p in processes}) == 2)
    owners = set()
    for family in (2, 23):
        observed = listeners(family, owner_ports=ports)
        require(observed is not None)
        owners.update(observed)
    require(owners == {(p['port'], p['pid']) for p in processes})
    return dict(version=1, processes=processes,
                listeners=[dict(port=port, pid=pid) for port, pid in sorted(owners)])


if __name__ == '__main__':
    try:
        import _wmi
        require(len(sys.argv) == 3)
        script = Path(__file__).resolve().with_name('lanya-panel-server.py')
        result = snapshot(int(sys.argv[1]), int(sys.argv[2]), script, _wmi.exec_query)
        print(json.dumps(result, separators=(',', ':')))
    except Exception:
        raise SystemExit(1) from None

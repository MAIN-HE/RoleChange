"""Check actual application executable, modules and sockets of this test process tree only."""
import json
from pathlib import Path
import sqlite3
import sys

root = Path(__file__).resolve().parents[1]
sys.path.append(str(root / "build" / "tools"))
import psutil

pid, stage, directory, expected = sys.argv[1:]
directory = Path(directory)
pids = directory / "children.json"
if stage == "live":
    owner = psutil.Process(int(pid))
    all_processes = [owner, *owner.children(recursive=True)]
    pids.write_text(json.dumps([[p.pid, p.create_time()] for p in all_processes]))
    apps = [p for p in all_processes if p.name() == "python.exe"]
    assert len(apps) == 1
    backend = apps[0]
    assert Path(backend.exe()) == Path(expected) / "runtime" / "python.exe"
    assert not any("dhlive" in value.lower() for value in backend.environ().values())
    modules, connections = set(), set()
    for p in all_processes:
        modules.update(x.path.lower() for x in p.memory_maps())
        for conn in p.net_connections(kind="tcp"):
            if conn.raddr and conn.raddr.port:
                assert conn.raddr.ip in ("::1", "127.0.0.1", "::ffff:127.0.0.1"), (p.name(),conn)
                connections.add(conn.raddr.port)
    assert not {7890, 18099, 18500}.intersection(connections)
    assert not any("dhlive" in name for name in modules)
    print(json.dumps(dict(count=len(all_processes), modules=len(modules),
                          localPorts=sorted(connections), foreignModules=0, ownedBackend=True)))
else:
    for identifier, started in json.loads(pids.read_text()):
        try:
            assert psutil.Process(identifier).create_time() != started, identifier
        except psutil.NoSuchProcess:
            pass
    db = sqlite3.connect(directory / "RoleChange" / "rolechange.sqlite3")
    settings = json.loads(db.execute("SELECT value FROM options WHERE key='settings'").fetchone()[0])
    assert settings["prompt"] == "测试关闭前保存草稿", "Last edit was lost"
    db.close()
    print(json.dumps(dict(remaining=0, savedDraft=True)))

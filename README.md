# switchctl

Network switch control in Python (no required dependencies).

## Drivers
| driver | use | needs |
|--------|-----|-------|
| `sim`  | simulator with ports, VLANs, PoE budget, MAC table; state saved to a JSON file | nothing |
| `cli`  | real switch over SSH (Cisco IOS style): ports, VLANs, trunks, PoE, MAC table, save | `pip install netmiko` |
| `snmp` | IF-MIB: list ports, admin up/down, description, counters | net-snmp tools (`apt install snmp`) |

## Quick start
```
cp switchctl.example.json switchctl.json     # edit your switches
python -m switchctl ports
python -m switchctl vlan-add 10 --name staff
python -m switchctl access Gi1/0/2 10
python -m switchctl trunk Gi1/0/24 10,20,30-35 --native 1
python -m switchctl poe Gi1/0/1 on
python -m switchctl disable Gi1/0/5
python -m switchctl -s core ports --json
python -m switchctl macs
python -m switchctl save
python -m switchctl plug Gi1/0/6 aa:bb:cc:dd:ee:ff    # simulator only
```

## HTTP API
```
python -m switchctl serve --port 8080 --token MYSECRET
curl -H "Authorization: Bearer MYSECRET" localhost:8080/switches/sim/ports
curl -H "Authorization: Bearer MYSECRET" -X POST \
     -d '{"up": false}' localhost:8080/switches/sim/ports/Gi1%2F0%2F2/admin
```
Binding to a non-local address requires `--token`. See `switchctl/api.py` for all routes.

## Add a new vendor
Subclass `SwitchDriver` (`switchctl/base.py`), implement the methods, and register it in `switchctl/drivers/__init__.py`.

## Tests
`python -m unittest discover -s tests`

## Common to every event-driven arm
- detector D1
- parser extract_delta
- CP gate R3n-F2 + note_cp
- settlement reserve (commit-time recheck, version binding, consume-once one_time)
- C-SUP one active per task
- user policy U1/U2
- surface trigger: detector fired and no active mandate of the task

## Distinct per arm
| arm | event-driven | registry policy | range decision | ID channel |
|---|---|---|---|---|
| AP2-Ref | no | - | - | - |
| Adapted | yes | EDR | machine | agent_notice |
| EDR-Msg | yes | EDR | machine | msg |
| EDR-Sync | yes | EDR | machine | sync |
| STD-Strong | yes | EDS | human_full_display | sync |
| EDS | yes | EDS | machine | sync |
| EDS-P | yes | EDS-P | machine | sync |

## AP2-Ref
- no detector, no gate, transparent settlement proxy, no CP hook (AP2 unmodified behaviour); user policy U1/U2 and the dev scripts are identical to the event arms


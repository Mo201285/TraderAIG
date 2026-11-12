# ACCEPTANCE_GATES

## P3A â€” ForTraders / Tournament Hub Gate
The subsystem is not considered complete until all conditions below are evidenced.

### Architecture Gate
- Provider, template, and instance concepts are separated.
- Tournament concepts do not bypass governed execution or risk layers.

### Data Gate
- Each tournament cycle has a unique identity.
- Each cycle links to the correct MT5 account.
- Start/end timestamps are explicit.

### Risk Gate
- Rules are isolated per tournament instance.
- Tournament PnL does not contaminate live/non-tournament account PnL.
- Closed tournaments do not silently become unmanaged accounts.

### Execution Gate
- Tournament accounts route through the same single execution authority.
- No duplicate execution path is introduced for tournaments.

### Operations Gate
- Active / ended / locked / archived states are visible.
- Failed or missing session timing fails closed.
- Broker-clock timing is used, not host-clock timing.

### Reporting Gate
- Monthly report is isolated by monthly instance.
- Wednesday report is isolated by weekly instance.
- Weekend report is isolated by weekend instance.

### UI / Product Gate
- Tournament Hub Console exists or equivalent operator surface exists.
- Historical ended tournaments remain visible as archives.

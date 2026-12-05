# DHCP reservations from Home Assistant Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An administrator fixes, changes and removes the LAN's DHCP
reservations from the "Serveur" dashboard's Network page, with no network
restart. The hand-written reservations are migrated into the same system.

**Architecture:**
- The system agent owns one file per reservation in a directory that dnsmasq
  watches (`dhcp-hostsdir`). It publishes the list as an MQTT sensor, and changes
  it through two `admin` WebSocket actions.
- `nivuus_wizard` exposes those actions as admin-only Home Assistant actions.
- A dashboard edit card calls them.
- A one-time migration tool moves the `dhcp-host` lines of `domain.conf` into the
  directory.

**Tech Stack:**
- Agent: TypeScript (jest).
- Dashboard: plain ES modules (`node --test`).
- Integration: Python, a Home Assistant custom integration (`make test` with
  python3; `make test-ha` with HA's helpers).

**Spec:** `docs/superpowers/specs/2026-12-05-dhcp-reservations-design.md` (this
repo, nivuus/home-manager). Read it first.

**Worktrees:**
- `nivuus/mqtt`: `/root/work/mqtt-dhcp`, branch `feat/dhcp-reservations` (from
  origin/main 3b20359). Tasks 1–5.
- `nivuus/home-manager`: `/root/work/hm-dhcp`, same branch name. Task 6.
- Task 7 is the release outline, run with the owner.

## Global Constraints

- **Code style.**
  - Code, comments, commit messages and log lines are in English.
  - Commit titles are conventional commits.
  - No source file over 500 lines.
  - Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Paths.**
  - Hosts directory: `/etc/dnsmasq-dhcp-hosts.d`, root 0755. Files are 0644.
  - `domain.conf` is `/etc/NetworkManager/dnsmasq-shared.d/domain.conf`. The agent
    only ever reads it; only the migration tool (Task 4) writes it.
  - Pid files: `/run/nm-dnsmasq-<bridge>.pid`. Bridges: `localBridge`
    (192.168.0.1/24), `publicBridge` (192.168.2.1/24), `internalBridge`
    (192.168.3.1/24). Read the subnets from `ip`, never hard-code them.
- **Never restart dnsmasq** and never touch NetworkManager connections from code.
  The only signal ever sent is SIGHUP.
- **The guest network** (`publicBridge`) is excluded: its devices are not offered,
  and its addresses are refused (`guest-network`).
- **Labels.** At most 64 Unicode code points, no line break or other control
  character. Any script is allowed. They are displayed verbatim.
- **Refusals** are `ActionResult` failures (`src/core/actionResult.ts`), never
  thrown. The codes, pinned across the two repos:
  - `invalid` (detail = field);
  - `not-connected`, `guest-network`, `wrong-network`;
  - `reserved-address` (the bridge's own, network or broadcast address);
  - `address-taken`, `address-leased`;
  - `legacy`, `pending-restart`, `bridge-down` (added in the final review);
  - `unknown-reservation`;
  - `write`, `unavailable`.
- **Success answer:** `{ ok: true, mac, ip, label, moves_at_renewal: boolean,
  signalled: string[], not_running: string[] }`. The two lists are bridge names.
- **No MQTT command topic** for these changes. The sensor is read-only.
- **The live host is never a test fixture.** Tests use temporary directories and
  injected readers.

## Review Focus

1. **MAC typed in another case or with dashes** (`02-00-00-00-00-0A`): it must
   resolve to the same reservation and file as `02:00:00:00:00:0a`, never a
   second one. Test in Task 1.
2. **A label in a non-Latin script or with emoji:** 64 code points must be
   accepted, even past 64 UTF-16 units or bytes. 65 code points must be refused.
   Test in Task 1.
3. **`internalBridge` down when the VM is off:** no pid file, or a stale one. That
   bridge must count as "not running" (it reads the files when it starts), never as
   `pending-restart` forever. Test in Task 2.
4. **Two reserve calls for the same address at once** (double click, a script and
   the card): exactly one succeeds, the other gets `address-taken`. Test in Task 2.
5. **A device seen by ARP at one address while its lease says another:** the
   current address offered and `address-leased` must use the lease. ARP only adds
   devices without a lease. Test in Task 2.

---

### Task 1: Reservation file format (agent, pure)

**Files:**
- Create: `src/features/network/dhcpHostsFile.ts`
- Test: `src/features/network/__tests__/dhcpHostsFile.test.ts`

**Interfaces:**
- Produces:
  - `normaliseMac(raw: string): string | null`: lowercase, colon-separated.
    Accepts `:` or `-`. Returns null for a malformed or multicast MAC (low bit of
    the first octet set).
  - `fileNameFor(mac: string): string`: `02-00-00-00-00-0a.conf`.
  - `checkLabel(label: string): 'ok' | 'too-long' | 'control'`.
  - `formatReservation(r: Reservation): string`: `# <label>\n<mac>,<ip>\n`. When
    the label is empty there is no comment line.
  - `parseReservation(text: string): Reservation | null`: null for anything that
    is not exactly that shape. The caller reports such a file as `foreign`.
  - `parseLegacyLines(domainConf: string): LegacyLine[]`: the
    `dhcp-host=MAC,IP` lines, each with the comment line just above, if any
    (`comment?: string`).
  - Types: `interface Reservation { mac: string; ip: string; label: string }` and
    `interface LegacyLine { mac: string; ip: string; comment?: string; line: number }`.

- [ ] **Step 1: Write the failing tests**
  - `normaliseMac('02-00-00-00-00-0A') === '02:00:00:00:00:0a'`.
  - `normaliseMac('01:00:5e:00:00:01') === null` (multicast).
  - `normaliseMac('zz:..') === null`.
  - `fileNameFor('02:00:00:00:00:0a') === '02-00-00-00-00-0a.conf'`.
  - `checkLabel` gives `'ok'` for 64 code points, including `'猫'.repeat(64)` and
    32 emoji built from surrogate pairs plus a 32-character Latin text. It gives
    `'too-long'` at 65, and `'control'` for `'a\nb'` and `'a‮b'`.
  - `parseReservation(formatReservation(r))` deep-equals `r`, for a label in
    Arabic and for an empty label.
  - `parseReservation('dhcp-host=…')` and an extra line both give null.
  - `parseLegacyLines` on a fixture copied from the spec's description: comments,
    `address=` lines, then
    `# Office printer\ndhcp-host=02:00:00:00:00:0A,192.168.0.68`. It returns the
    normalised MAC, the IP, that comment, and the line number.

- [ ] **Step 2: Run** `npx jest src/features/network/__tests__/dhcpHostsFile.test.ts`.
  Expected: FAIL, module not found.

- [ ] **Step 3: Implement** the functions above. Count code points with
  `[...label].length`. Detect control characters with `/[\p{Cc}\p{Cf}]/u`.

- [ ] **Step 4: Run** the same command. Expected: PASS.

- [ ] **Step 5: Commit** `feat(dhcp): reservation file format`.

### Task 2: Reservation store (agent)

**Files:**
- Create: `src/features/network/dhcpReservations.ts`
- Test: `src/features/network/__tests__/dhcpReservations.test.ts`

**Interfaces:**
- Consumes: Task 1, and `failure`/`ActionResult` from `src/core/actionResult.ts`.
- Produces: `class DhcpReservationStore`, built with injected dependencies (all
  async, so tests never touch the host):
  ```ts
  interface StoreDeps {
    hostsDir: string; domainConfPath: string;
    bridges(): Promise<{ name: string; address: string; prefix: number; running: boolean; startedAt?: number }[]>;
    devices(): Promise<{ mac: string; ip: string; bridge: string; fromLease: boolean; hostname?: string; vendor?: string }[]>;
    domainConfChangedAt(): Promise<number>;      // mtime, ms
    hup(bridge: string): Promise<boolean>;        // false when that instance is not running
  }
  ```
  - `snapshot(): Promise<StoreSnapshot>`: returns `{ reservations: (Reservation & { bridge: string })[],
    legacy: { mac, ip, bridge }[], stale_bridges: string[], hostsdir_configured: boolean, foreign: string[] }`.
  - `reserve(params: Record<string, unknown>): Promise<ActionResult>`.
  - `release(params: Record<string, unknown>): Promise<ActionResult>`.
- Real `deps` (`createHostDeps()` in the same file):
  - `bridges` from `ip -j addr show` (`execute_argv`), plus `/run/nm-dnsmasq-<name>.pid`
    and the start time from `/proc/<pid>/stat` field 22 converted with the
    clock-tick rate and the boot time.
  - `devices` from the `ConnectedDevices` readers (leases first, ARP only for MACs
    with no lease).
  - `hup` with `process.kill(pid, 'SIGHUP')`. An `ESRCH` error, or a missing pid
    file, means not running.

- [ ] **Step 1: Confirm the temporary file name dnsmasq skips.** Read
  `src/inotify.c` and `src/option.c` of dnsmasq 2.91 (Debian source package or
  `thekelleys.org.uk`). Write down, in a comment at the top of
  `dhcpReservations.ts`, which names it ignores in a hostsdir. Expected: names
  beginning with `.` or ending with `~`. If not, use whatever the source says.

- [ ] **Step 2: Write the failing tests.** A temporary `hostsDir`, a fake `deps`
  with `localBridge` 192.168.0.1/24 running, `internalBridge` 192.168.3.1/24 not
  running, and `publicBridge` 192.168.2.1/24 running.
  - **New reservation:** reserving `02-00-00-00-00-0A` at its leased address .68
    writes exactly `02-00-00-00-00-0a.conf`, mode 0644. The answer is
    `{ok:true, moves_at_renewal:false, signalled:[], not_running:[]}`: a new file
    needs no HUP.
  - **Change:** a second reserve of that MAC at .70 rewrites the file and HUPs every
    running bridge. `signalled` holds `localBridge` and `publicBridge`,
    `not_running` holds `internalBridge`, and `moves_at_renewal` is true.
  - **Release:** removes the file and HUPs. Releasing an unknown MAC gives
    `unknown-reservation`.
  - **Refusals, one test each:**
    - malformed MAC → `invalid`/`mac`;
    - a MAC not in `devices()` and with no file → `not-connected`;
    - a device on `publicBridge`, or an IP in 192.168.2.0/24 → `guest-network`;
    - a device on `localBridge` asking for 192.168.3.9 → `wrong-network`;
    - .1, .0 or .255 → `reserved-address`;
    - an IP reserved by another MAC's file → `address-taken`;
    - an IP held by another MAC's lease → `address-leased`;
    - an IP or MAC in a legacy `domain.conf` line → `address-taken` and `legacy`;
    - a 65-code-point label → `invalid`/`label`.
  - **Pending restart:** with `domainConfChangedAt` later than `localBridge`'s
    `startedAt`, any reserve or release touching a 192.168.0.x address gives
    `pending-restart`. `snapshot().stale_bridges` is `['localBridge']`. A bridge
    with `running:false` is never stale (Review Focus 3).
  - **Concurrency:** two concurrent `reserve` calls for the same IP and different
    MACs give one `ok` and one `address-taken` (Review Focus 4).
  - **ARP versus lease:** a device with an ARP entry at .80 and a lease at .81
    offers and checks .81 (Review Focus 5).
  - **Foreign files:** a non-matching file in the directory is listed in `foreign`
    and left untouched. (The final review made the MACs and addresses it names
    block a reservation, `address-taken`.)
  - **Configured:** `hostsdir_configured` is true only when `domain.conf` holds
    `dhcp-hostsdir=<hostsDir>`.

- [ ] **Step 3: Run** `npx jest src/features/network/__tests__/dhcpReservations.test.ts`.
  Expected: FAIL.

- [ ] **Step 4: Implement.**
  - Serialise `reserve` and `release` with a promise-chain mutex inside the store.
  - Write atomically: a temporary file in `hostsDir` named as found in Step 1,
    fsync, rename. Reuse the pattern of `src/features/vpn/atomicFile.ts`, but with
    mode 0644, as an extra exported function there
    (`writeFileAtomic(file, content, mode)`).
  - The file stays under 500 lines. If it grows past that, move `createHostDeps`
    to `dhcpHostDeps.ts`.

- [ ] **Step 5: Run** the tests. Expected: PASS. Then run `npx jest`. Expected:
  the whole suite passes.

- [ ] **Step 6: Commit** `feat(dhcp): reservation store over dnsmasq's hosts directory`.

### Task 3: Feature, sensor and admin actions (agent)

**Files:**
- Create: `src/features/network/DhcpReservationsFeature.ts` (a `BaseFeature`).
- Modify:
  - `src/core/Agent.ts` (the `availableFeatures` map: `dhcp_reservations`);
  - `config/agent.yaml` (`dhcp_reservations: { enabled: true, update_interval_seconds: 300 }`);
  - `src/websocket/types.ts` (`admin` actions: `'dhcp_reserve' | 'dhcp_release'`);
  - `src/features/admin/adminWebSocketHandlers.ts`;
  - `debian/postinst.sh` (create `/etc/dnsmasq-dhcp-hosts.d`, root 0755, when absent).
- Test:
  - `src/features/admin/__tests__/adminDhcp.test.ts`;
  - `src/features/network/__tests__/DhcpReservations.test.ts`.

**Interfaces:**
- Consumes: Task 2's `DhcpReservationStore` and `createHostDeps()`.
- Produces:
  - **The sensor.** MQTT discovery `sensor`, object id `dhcp_reservations`,
    unique_id `<device id>_dhcp_reservations_list` (ruling 1 of the ledger).
    - State: the count of `reservations`.
    - JSON attributes: exactly `snapshot()` (`reservations`, `legacy`,
      `stale_bridges`, `hostsdir_configured`, `foreign`).
    - Published at start, every `update_interval_seconds`, and right after every
      successful change.
  - **The feature's methods:**
    `reserve(params): Promise<ActionResult>` and
    `release(params): Promise<ActionResult>`. Each delegates to the store, then
    republishes.
  - **The admin actions:** `dhcp_reserve` (`mac`, `ip`, `label?`) and
    `dhcp_release` (`mac`). When the feature is off, they answer
    `unavailable('dhcp_reservations')`. A non-string field gives
    `malformed(field)`.

- [ ] **Step 1: Write the failing tests.**
  - **Admin actions** (`adminDhcp.test.ts`, following `adminPppoe.test.ts`):
    - they reach the feature's methods with the params unchanged;
    - `unavailable` without the feature;
    - `invalid`/`ip` when `ip` is a number.
  - **The feature** (`DhcpReservations.test.ts`, following an existing feature test
    with a mocked `MqttClient`):
    - discovery publishes unique_id `nivuus_dhcp_reservations`;
    - a successful `reserve` republishes the attributes;
    - a refused one does not.

- [ ] **Step 2: Run** `npx jest src/features/admin/__tests__/adminDhcp.test.ts src/features/network/__tests__/DhcpReservations.test.ts`.
  Expected: FAIL.

- [ ] **Step 3: Implement.**
  - In `registerAdminHandlers`, find the feature by class, as the others are found.
  - Update the header comment's list of actions.
  - Update the root `CLAUDE.md`, as the repo's rule asks: one paragraph saying the
    agent owns `/etc/dnsmasq-dhcp-hosts.d` and never edits `domain.conf`.

- [ ] **Step 4: Run** `npm run build && npx jest`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(dhcp): publish reservations and change them through admin actions`.

### Task 4: Migration tool (agent)

**Files:**
- Create: `src/cli/migrateDhcpHosts.ts`: the pure planner, plus `main()`.
- Modify: `src/cli/index.ts` and `src/index.ts`: the command
  `mqtt-system-agent migrate-dhcp-hosts`, which reads no agent configuration (the
  .deb installs only the executable, so there is no separate `bin/` entry).
- Test: `src/cli/__tests__/migrateDhcpHosts.test.ts`.

**Interfaces:**
- Consumes: Task 1's `parseLegacyLines`, `formatReservation`, `fileNameFor` and
  `checkLabel`, and Task 2's atomic writer.
- Produces:
  - `planMigration(domainConf, existing, labels?, foreign?)`: `{ files, newDomainConf,
    conflicts, shortened, skipped, removed }`;
  - `main(argv)`: `mqtt-system-agent migrate-dhcp-hosts [--dry-run] [--label <mac>=<text>]...`.
    - `--dry-run` prints the plan. `--label` sets a MAC's label over its comment;
      a label the rules refuse is refused, never cut. Unknown options are refused.
    - Without `--dry-run`, `main` refuses unless `domain.conf` names the hosts
      directory, backs `domain.conf` up into `/var/backups/nivuus/` (outside every
      directory dnsmasq loads), writes the files, then `domain.conf`, then runs
      `dnsmasq --test --conf-file=/dev/null --conf-dir=<dir of domain.conf>`.
    - On any conflict it exits 1 before writing anything; on a failed test it
      rolls back (content and times of `domain.conf`, written files).

- [ ] **Step 1: Write the failing tests.**
  - **A legacy line** becomes `<mac>.conf` with its comment as the label, or the
    `--label` text when one is given for that MAC.
  - **A comment over 64 code points** gives an empty label, never a cut one, and
    is listed in `shortened` (ruling 20).
  - **The new `domain.conf`:**
    - it has no `dhcp-host=` line, and the comment line just above each one is
      removed too;
    - every other line is kept byte for byte, the `dhcp-hostsdir=` line included;
    - it gains `# DHCP reservations: managed from Home Assistant (Serveur → Network), files in /etc/dnsmasq-dhcp-hosts.d`.
  - **An existing file** with the same MAC and IP is skipped. With another IP, or a
    file that is not a reservation file in the way, it becomes a conflict.

- [ ] **Step 2: Run** `npx jest src/cli/__tests__/migrateDhcpHosts.test.ts`.
  Expected: FAIL.

- [ ] **Step 3: Implement** the planner and `main`. `main` refuses to run unless
  it is root.

- [ ] **Step 4: Run** the tests, then `npm run build`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(dhcp): one-time migration of the hand-written reservations`.

### Task 5: Dashboard card on the Network page (agent repo, `ha-dashboard/`)

**Files:**
- Create: `ha-dashboard/src/edit/reservations-card.js`, tag
  `nivuus-reservations-card`, type `custom:nivuus-reservations-card`.
- Modify:
  - `ha-dashboard/src/model/network.js`: `reservations: q.id('dhcp_reservations')`
    on the model.
  - `ha-dashboard/src/views/network.js`: the card goes after the interfaces section
    and before the per-bridge device tables. It takes the device entities of
    `localBridge` and `internalBridge` only.
  - `ha-dashboard/src/views/templates.js`: `devicesTable` gains a "Fixed" column,
    `✓` when the MAC is in the sensor's `reservations`.
  - `ha-dashboard/src/nivuus-server.js`: register the element as the zone card is
    registered.
  - `ha-dashboard/src/edit/admin-service.js`: nothing new is expected. `callAdmin`
    and `agentFailure` already fit.
  - `ha-dashboard/src/i18n/en-edit.js`, `fr-edit.js`, `en-admin.js` and
    `fr-admin.js`: the strings below, plus `col.fixed` in the label files.
  - `ha-dashboard/README.md`: add one line to the Layout table.
- Test:
  - `ha-dashboard/test/reservations.test.js`;
  - extend `test/views.test.js` and `test/i18n.test.js` (the latter checks that
    every English key has a French one).

**Interfaces:**
- Consumes:
  - the sensor of Task 3;
  - the actions `nivuus_wizard.reserve_address` (`mac`, `ip`, `label`) and
    `release_address` (`mac`) of Task 6, through `callAdmin`.
- Card config: `{ reservations: <entity>, devices: [<entity>, …] }`.
- Exported pure helpers, tested without DOM:
  - `rowsOf(hass, config)`: sorted by IP. Each row is
    `{ mac, ip, label, bridge, shown, state: 'active' | 'legacy' | 'pending' }`,
    where `shown` is the label, else the hostname, else the vendor, else the MAC.
  - `choicesOf(hass, config)`: the connected devices without a reservation, sorted
    by name. Each is `{ mac, ip, text: '<name> — <ip>' }`.
  - `outcomeText(t, result)`: says `reservation.moves` when `moves_at_renewal`.

Strings: the `reservation.*` keys in `ha-dashboard/src/i18n/{en,fr}-edit.js` (title,
add, device, address, label, save, edit, remove, confirmRemove, moves, legacy,
pending, notConfigured, none) and one `admin.dhcp.<code>` reason per refusal code in
`{en,fr}-admin.js`, worded "Refused, nothing was changed: {reason}." The French
strings use typographic apostrophes and a space before `:` and `?`.

- [ ] **Step 1: Write the failing tests.**
  - `rowsOf`:
    - it shows legacy entries as `state: 'legacy'`;
    - it shows rows whose bridge is in `stale_bridges` as `'pending'`;
    - it uses the label else the hostname else the MAC.
  - `choicesOf`:
    - it never offers a `publicBridge` device;
    - it leaves out reserved MACs, comparing MACs case-insensitively.
  - `outcomeText`: `moves_at_renewal: true` yields the `moves` sentence, with name
    and IP, in French.
  - **The view:** `network()` places one `custom:nivuus-reservations-card` before
    the device tables, with exactly the local and internal device entities.
  - **i18n:** the new keys exist in both languages.

- [ ] **Step 2: Run** `cd ha-dashboard && node --test`. Expected: FAIL.

- [ ] **Step 3: Implement the card**, mirroring `zone-card.js`:
  - Edit and Delete on each row; confirmation on the line itself.
  - The add form:
    - a device select;
    - the address, pre-filled from the choice and checked against the `IPV4`
      pattern of `zone-card.js`;
    - a label, pre-filled with hostname or vendor.
  - Disabled for non-administrators and when `!hasActions`, as the zone card does.
  - Legacy and pending rows are read-only.
  - Names render as text nodes, never as HTML.

- [ ] **Step 4: Run** `node --test`. Expected: PASS. Then run `npm test` at the
  repo root. Expected: PASS.

- [ ] **Step 5: Commit** `feat(dashboard): fixed addresses card on the Network page`.

### Task 6: Admin actions in `nivuus_wizard` (home-manager repo)

**Files** (in `/root/work/hm-dhcp/stack/config/custom_components/nivuus_wizard/`):
- Modify:
  - `const.py`: `SERVICE_RESERVE_ADDRESS = "reserve_address"`,
    `SERVICE_RELEASE_ADDRESS = "release_address"`, `ATTR_MAC = "mac"`,
    `ATTR_IP = "ip"`, `ATTR_LABEL = "label"`, `DHCP_TIMEOUT = 30`;
  - `actions.py`:
    - in `build_command`, `reserve_address` becomes `dhcp_reserve`
      `{mac, ip, label?}`, and `release_address` becomes `dhcp_release {mac}`,
      both feature `admin`;
    - `FAILURES` gains the new codes of the Global Constraints;
  - `services.py`: schemas.
    - `reserve_address`: `mac` and `ip` required, as `cv.string`; `label` optional.
    - `release_address`: `mac` required.
    - Shape only: the rules are the agent's.
  - `services.yaml`, `strings.json`, `translations/en.json`, `translations/fr.json`:
    the two actions, their fields, and one exception per new failure code;
  - `manifest.json`: version `1.3.0`.
- Modify docs:
  - `docs/claude/mqtt-admin-commands.md`: add the two actions to "The actions"
    list, and note that no ACL line is needed (no MQTT topic);
  - `CLAUDE.md`: the `nivuus_wizard` line mentions DHCP reservations.
- Test:
  - `tests/test_wizard_actions.py`;
  - `tests/ha/test_wizard_services.py`.

**Interfaces:**
- Consumes: the agent's actions (Task 3) and codes (Global Constraints).
- Produces: `nivuus_wizard.reserve_address` and `nivuus_wizard.release_address`,
  admin-only, returning the agent's result as response data.

- [ ] **Step 1: Write the failing tests.**
  - `build_command('reserve_address', {mac, ip})` gives
    `command('action','admin','dhcp_reserve',{mac, ip})` with `DHCP_TIMEOUT`.
    With a `label`, the label is passed through unchanged, an Arabic label
    included.
  - `release_address` gives `dhcp_release {mac}`.
  - `failure_key` maps each new code to a key present in `strings.json`.
  - In `make test-ha`:
    - a non-admin caller is refused before the agent is contacted;
    - an admin call answers the stand-in agent's result;
    - a refusal raises the translated error carrying the code.

- [ ] **Step 2: Run** `make test` and `make test-ha`. Expected: the new tests fail.

- [ ] **Step 3: Implement** the changes listed in Files.

- [ ] **Step 4: Run** `make test` and `make test-ha`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(nivuus-wizard): reserve and release DHCP addresses`.

### Task 7: Release and migration (with the owner)

An outline only: nothing here runs without the owner's go-ahead at each **ask**
step. The host's own checks before and after a LAN restart belong to its private
runbook, not to this repo.

- [ ] **Step 1:** Open both PRs (English conventional titles, body ending with the
  Claude Code line). Wait for green CI. `mqtt`'s `main` is protected: merge with
  **squash**, and only when the owner asks.
- [ ] **Step 2 (ask):** Deploy: `nivuus update mqtt`; the dashboard with
  `scripts/deploy-ha-dashboard.sh` (then point the resource at the printed URL);
  `nivuus update home-manager`; restart HA.
  - Expected: the Network page shows the card, the legacy rows marked "To
    migrate", and `hostsdir_configured: true`.
- [ ] **Step 3 (ask):** Run
  `sudo mqtt-system-agent migrate-dhcp-hosts --dry-run [--label <mac>=<text>]...`,
  show the owner the plan (files, removed lines, labels not kept, conflicts),
  then run it without `--dry-run`.
  - Expected: one file per legacy line, `dnsmasq --test` passes, the backup is in
    `/var/backups/nivuus/`, and the rows show "Applies after the next network
    restart".
- [ ] **Step 4 (ask):** Restart each LAN bridge's connection at a time the owner
  chooses. A bridge that is down (a VM's network while the VM is off) is done when
  it next comes up.
  - Expected: `stale_bridges` and `legacy` are empty.
- [ ] **Step 5:** Verify: fix one device from the card, check that its file
  appears and that the dnsmasq log shows no restart; remove it (a SIGHUP) and check
  the log again.

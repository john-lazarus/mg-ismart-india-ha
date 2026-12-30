# MG iSMART India

Lean Home Assistant custom integration for MG iSMART India vehicles.

India-only by design: it uses the MG India servers directly instead of carrying the EU/AU/ROW abstractions from the generic MG/SAIC integration.

Don't run this and the MG SAIC integration (townsmcp/mg-saic-ha) on the same MG India account at the same time: they keep logging each other out and double the polling.

- **Use a secondary account.** MG India allows one login per account, so share your car with a second MG account and use that one here. Your phone app then stays signed in.
- **Remote controls.** Turn on "Allow remote controls" under Configure to use AC, lock and Find My Car. Adding your PIN is optional, but recommended while MG is still moving cars between servers.
- **AC starts the engine on petrol cars.** Never use it in a closed garage.
- **MG India seems to be midway through moving to a newer server.** This version tries the new one first and falls back to the old one. To use only one of them, change "MG server" under Configure.

Multi-factor login (the SMS code) isn't supported yet: switch it off in the MG app's security settings first.

## Current scope
- phone/password login
- vehicle selection
- status polling
- doors/windows/boot/bonnet/lock/fuel/range/odometer/temperature/aux battery/CAN sensors
- EV battery level, charging state, plug state, charge time remaining, charging completion time and charging duration (electric models only)
- dynamic capability discovery
- GPS location (device tracker) and speed, only while the car reports a usable fix
- tyre pressures (only if the car reports them), side lights, dipped beam and main beam
- EV battery energy, distance and energy since last charge, charging voltage and current
- a Last Update diagnostic sensor showing when Home Assistant last refreshed successfully
- optional remote controls for climate, lock/unlock, windows, sunroof, tailgate, find-my-car, heated seats where supported

Polling is adaptive and set under Configure: every 30 minutes while parked (5 to 1440), every 5 minutes while charging, the AC is running or the car is moving (1 to 60).

If you add several cars from the same MG account, they share one login and take turns, so they no longer log each other out.

To switch an existing vehicle to a different MG account, use the entry's **Reconfigure** action (Settings → Devices & services → MG iSMART India). Enter the new account's phone number and password. The car must be shared with that account first. The integration keeps the existing vehicle, entity IDs and polling settings. Switching accounts clears the saved control PIN and disables remote controls; turn them on under Configure if you want them. Changing only the password updates all entries for that account. If joining an account already configured in Home Assistant, use its configured password, or re-authenticate that account first. If the original account can no longer sign in (for example MFA has been enabled), the authentication repair also lets you change the mobile number to another authorised account without turning MFA off on the original account.

AC on/off goes through MG's servers, so it only works if your MG account has the paid remote AC subscription where MG requires one.

This project is not affiliated with MG, SAIC, or JSW MG Motor India.


## v1.2.0b1 (beta)

- Seat ventilation for the driver and passenger seat of the Hector Tomahawk, when "Allow remote controls" is on. The car must be switched off and locked. Thanks to @dhiru1602.
- Commands that worked on the Tomahawk no longer end as unknown because its clock is a second ahead.
- Plugged In and Battery Energy on the Comet no longer change for a single wrong reading while it is parked.
- Charging Power shows 0 while driving.

## v1.1.2

- The Hector Tomahawk EV now shows Battery and the charging sensors instead of Fuel Level. It also gets windows and sunroof controls when "Allow remote controls" is on.
- New Car On sensor. The car is also read at the active interval while it is on. Thanks to @dhiru1602.
- New Distance Today sensor for electric cars. It is the car's own counter: a Comet keeps showing the last day's distance until its next drive. Thanks to @dhiru1602.
- A car can be moved to another MG account under Reconfigure, or in the login repair, and keeps its entities. Thanks to @amanzoshee.
- Speed on the Comet was ten times too low.
- Wrong battery, range and battery energy readings are replaced by the last good one.
- Battery Energy on the Comet stays on its real pack size after the car has used some.
- Windows and sunroof: the car is read again before an error is shown.
- Charge Time Remaining no longer shows 136 hours when a charge starts.
- No tailgate control on cars that MG lists without one.
- Needs Home Assistant 2025.1 or newer.

## v1.1.1

- Charging Duration stops when the charge ends. The Comet kept counting after that.

## v1.1.0

- New "MG server" setting, at setup and under Configure: Automatic, newer server only or older server only. Leave it on Automatic unless a reading is wrong or login fails.
- The diagnostics file shows which server the last reading came from.
- Removed the Handbrake sensor. MG's value flips on and off while the car is parked.


## v1.0.0

- Uses MG India's newer server first and falls back to the old one. MG seems to be midway through moving, so things may change.
- Adds the Hector Tomahawk EV.
- Charging data now works on secondary accounts.
- Battery Energy is corrected on the ZS EV and Comet.
- AC won't start on a Comet while it's plugged in, and now says so.
- The PIN is now optional for remote controls. There's a new "Allow remote controls" setting, which stays off if you never saved a PIN.
- The last saved reading is available when the car doesn't answer.
- Shows MG's own reason when a command is refused.
- Thanks to @townsmcp, whose work on MG's global servers helped with this one.


## v0.1.1

Fixes India TAP login/gateway authentication, vehicle list parsing, status polling, and clarifies that setup expects a 10 digit Indian mobile number without +91.


## v0.1.2

Filters the MG India stale driver-window false-positive seen when the vehicle is otherwise closed and locked. Adds a Refresh Status button so Home Assistant can request fresh values on demand.


## v0.1.3

Adds MG iSMART India brand assets for HACS/Home Assistant using the supplied MG logo.


## v0.1.4

Exposes PIN-gated remote control entities even when the India feature endpoint does not report capabilities: climate, door lock, windows, sunroof, find my car, tailgate, and heated seats. Controls still require the vehicle control PIN to be configured.


## v0.1.5

Adds a proper options/configure workflow for entering, updating, or clearing the vehicle control PIN after initial setup. The integration reloads after options changes so remote-control entities become available without deleting and recreating the integration.


## v0.1.6

Fixes the Configure/options gear error on current Home Assistant versions by using the new OptionsFlow config_entry API. Also adds the missing climate temperature unit required by Home Assistant when adding the vehicle AC control entity.


## v0.1.7

Bug-hunt/QOL pass: fixes control calls so they log in before PIN verification and poll using the returned event id, redacts phone/VIN/PIN/password from diagnostics, handles invalid PINs in the options flow without a UI crash, increases status polling tolerance, and adds regression tests for these paths.


## v0.1.8

Fixes MG India remote-control parameter payloads for door lock/unlock, climate, find-my-car, tailgate, windows, sunroof, and heated seats. Also adds a safe diagnostics boolean showing whether a control PIN is configured, without exposing the PIN or hash.


## v0.1.9

Adds an app-like per-vehicle remote-command busy state so other remote controls are unavailable while MG is processing a command, with Remote Command In Progress and Last Remote Command entities for visible feedback. Optional controls that are not reported for a vehicle, such as windows/sunroof/tailgate/heated seats, are no longer exposed by default. Control polling now retries once after a transient malformed TAP control response and waits longer for MG command completion.


## v0.1.10

Retries transient malformed TAP login responses seen immediately after Home Assistant restart, reducing startup unavailable states that required manual integration reload. Door lock/unlock now treats a vendor command timeout as success only if a fresh status read proves the requested lock state was actually reached.


## v0.1.11

Fixes ZS/Astor lock commands failing at PIN verification with TAP result 2 by refreshing the TAP session and retrying PIN verification once before sending the remote-control command.


## v0.2.0

Uses the mg-ismart-india-client 0.2.1 package instead of the bundled protocol code. Adds EV battery and charging sensors (Battery, Charging, Plugged In, Charge Time Remaining, Charging Duration) for electric models. The control PIN is 4 digits, and a remote command whose result the car can't confirm now reports an error instead of being resent.


## v0.2.1

Uses the mg-ismart-india-client 0.3.0 package. Adds a Charging Power sensor for electric models. Shows a clear message when multi-factor login is on for the MG account.


## v0.7.0

ZS EV battery and charging readings now work on cars that send the longer charging message.
New Charging Status Time sensor shows how old the charging data is.
Uses mg-ismart-india-client 1.4.1.
Thanks to Aman Joshi (@amanzoshee).

## v0.5.0

Heated seats no longer switch the other seat off, and each select shows the car's own level.
New Charging Completion Time sensor for electric models.
A car that doesn't answer is no longer asked a second time in the same refresh.
Uses mg-ismart-india-client 1.2.0 (which also confirms lock/unlock from the car's status when MG doesn't confirm).

## v0.4.0

Uses mg-ismart-india-client 1.0.0: one login session serves several cars on the same account, and the integration waits longer for a sleeping car to answer. A car that does not answer at setup is retried at its parked interval instead of every minute, so Home Assistant no longer keeps waking it.

## v0.3.3

Uses mg-ismart-india-client 0.3.2, which logs in again when another login takes over the MG account (for example when a second car is added), instead of failing until Home Assistant restarts.

## v0.3.2

The AC uses Home Assistant's native temperature unit on newer versions. CAN Bus Active and Last Vehicle Activity are now diagnostic and off by default for new installs, because the car wakes up to answer each status poll, so they always read as active.

## v0.3.1

Parked cars now really use the parked interval: a status poll wakes the car, so CAN bus activity no longer counts as active.

## v0.3.0

Adds a GPS device tracker and Speed sensor, tyre pressure sensors, side/dipped/main beam sensors, EV Battery Energy, Distance Since Last Charge, Energy Since Last Charge, Charging Voltage and Charging Current sensors, and a Last Update diagnostic sensor. Adds Configure options for the parked and active polling intervals. Cars on the same MG account now share a single login. Note: the default parked poll interval changes from 3 minutes to 30 minutes (5 minutes while charging, AC running or the car is moving); lower it under Configure if you want the old behaviour.

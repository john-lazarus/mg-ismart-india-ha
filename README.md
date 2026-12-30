<h1 align="center">MG iSMART India</h1>

<p align="center">Your MG car in Home Assistant. For MG cars in India.</p>

<p align="center">
  <a href="https://github.com/john-lazarus/mg-ismart-india-ha/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/john-lazarus/mg-ismart-india-ha?label=release&color=2563eb"></a>
  <a href="https://github.com/john-lazarus/mg-ismart-india-ha/releases/latest"><img alt="Release date" src="https://img.shields.io/github/release-date/john-lazarus/mg-ismart-india-ha?label=released&color=2563eb"></a>
  <a href="#install"><img alt="Needs Home Assistant 2025.1 or newer" src="https://img.shields.io/badge/Home%20Assistant-2025.1%2B-2563eb?logo=homeassistant&logoColor=white"></a>
  <a href="https://github.com/john-lazarus/mg-ismart-india-ha/actions/workflows/tests.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/john-lazarus/mg-ismart-india-ha/tests.yml?branch=master&label=tests&logo=github"></a>
  <a href="https://github.com/john-lazarus/mg-ismart-india-ha/blob/master/LICENSE"><img alt="MIT license" src="https://img.shields.io/github/license/john-lazarus/mg-ismart-india-ha?color=2563eb"></a>
</p>

<p align="center">
  <a href="https://buymeacoffee.com/trusmith"><img alt="Buy Me a Coffee" src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" height="41"></a>
</p>

## Before you start

- **Use a second MG account.** MG India allows one login per account. Share your car with a second account in the MG app and use that one here, so your phone app stays signed in.
- **Switch off the SMS code** (multi-factor login) for that account in the MG app's security settings. It isn't supported yet.
- **Don't use the MG SAIC integration with the same account.** The two keep logging each other out.

## Install

[![Open this repository in Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=john-lazarus&repository=mg-ismart-india-ha&category=integration)

1. Click the button, or add this link yourself: `https://github.com/john-lazarus/mg-ismart-india-ha`
   - Home Assistant 2026.11 or newer: **Settings → Marketplace → Add from link**. You have to connect GitHub there once.
   - Older versions with HACS: **HACS → ⋮ → Custom repositories**, type **Integration**.
2. Install **MG iSMART India** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and search for **MG iSMART India**.
4. Enter the 10-digit mobile number without +91 and the password, then pick your car. Repeat this for each car.

To install by hand, copy `custom_components/mg_ismart_india` into your `config/custom_components` folder and restart.

## What you get

- **Every car:** doors, windows, boot, bonnet, lock, range, odometer, temperatures, 12 V battery, lights, location, speed and whether the car is on. Fuel level on petrol and diesel cars, tyre pressures if the car reports them.
- **Electric cars:** battery level and energy, charging, plugged in, charging power, voltage and current, time remaining, and distance and energy since the last charge.
- **Remote controls, where the car has them:** AC, lock, windows, sunroof, tailgate, heated seats and Find My Car.

Owners use it with the Comet, Astor, ZS EV, Windsor, Gloster and Hector Tomahawk. Not every feature has been tried on every car.

## Remote controls

They are off at first. Turn on **Allow remote controls** under **Configure**.

- **AC starts the engine on petrol cars.** Never use it in a closed garage.
- AC works only if your MG account has the paid remote AC subscription, where MG requires one.
- The PIN is optional, but recommended while MG is still moving cars to its newer server.

## How often it reads the car

Every 30 minutes while parked, and every 5 minutes while the car is on, moving, charging or running the AC. You can change both under **Configure**. Each reading wakes the car, so don't set the parked time too low.

## Changing the account or password

Use **Reconfigure** on the integration's entry. The car, its entities and your settings stay. Share the car with the new account first. After a change of account, remote controls are off and the PIN is cleared, so set them again under **Configure**.

## If something is wrong

MG India seems to be midway through moving to a newer server. The integration tries that one first and falls back to the older one. If a reading looks wrong or the login fails, try the other **MG server** under **Configure**.

Still wrong? [Open an issue](https://github.com/john-lazarus/mg-ismart-india-ha/issues) with your car's model and the diagnostics file from the integration's page. Your phone number, password, PIN and VIN are removed from that file.

## Release notes

See [Releases](https://github.com/john-lazarus/mg-ismart-india-ha/releases).

## License

MIT License. Copyright (c) 2026 John Lazarus.

This project is not affiliated with MG, SAIC, or JSW MG Motor India.

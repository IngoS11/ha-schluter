[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![Latest release](https://img.shields.io/github/v/release/IngoS11/ha-schluter?include_prereleases)](https://github.com/IngoS11/ha-schluter/releases)
[![Maintained](https://img.shields.io/maintenance/yes/2027.svg)](https://github.com/IngoS11/ha-schluter)

# Schluter DITRA-HEAT-E-WiFi for Home Assistant

Connect North American Schluter DITRA-HEAT-E-WiFi thermostats to Home Assistant
through Schluter's cloud service.

## Install

In Home Assistant Marketplace or HACS, add
`https://github.com/IngoS11/ha-schluter` as a custom **Integration** repository,
install it, and restart Home Assistant. Then go to **Settings > Devices & services
> Add integration** and select **Schluter**.

Enter your Schluter account credentials when prompted. If Schluter later rejects
the saved credentials, Home Assistant should ask you to reauthenticate.

## Features

- Climate control with manual, schedule, and away modes
- Temperature, power, and price sensors
- Optional energy estimate, online status sensor, and heating transition events

The energy sensor estimates use from measured wattage while heating; it is not a
cumulative energy reading reported by Schluter.

## Compatibility and help

This integration supports the North American Schluter cloud service. European
thermostats and DITRA-HEAT-E-RS1 thermostats using `schluterditraheat.com` are
not supported.

For help, open an [issue](https://github.com/IngoS11/ha-schluter/issues). You can
download redacted diagnostics from the integration page to include with a report.

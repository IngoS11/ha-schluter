[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![Maintenance](https://img.shields.io/maintenance/yes/2026.svg)](https://github.com/IngoS11/ha-schluter/commits/main)
[![Latest release](https://img.shields.io/github/v/release/IngoS11/ha-schluter?include_prereleases)](https://github.com/IngoS11/ha-schluter/releases)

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
- Temperature and power sensors
- Optional price sensor and energy usage sensors for today, the last 7 days,
  and the last 30 days
- Optional online status sensor and heating transition events

The energy sensors report Schluter's usage totals for today, the last 7 days,
and the last 30 days. They update every 15 minutes and are rolling period
totals, not lifetime counters.

## Compatibility and help

This integration supports the North American Schluter cloud service. European
thermostats and DITRA-HEAT-E-RS1 thermostats using `schluterditraheat.com` are
not supported.

For help, open an [issue](https://github.com/IngoS11/ha-schluter/issues). You can
download redacted diagnostics from the integration page to include with a report.

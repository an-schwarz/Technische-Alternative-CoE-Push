# Technische Alternative CoE Push

[![GitHub Release][releases-shield]][releases]
[![hacs][hacsbadge]][hacs]

Home Assistant integration that exchanges values with a [Technische Alternative][taWebsite] C.M.I. via
CAN over Ethernet (CoE). Received values arrive in Home Assistant immediately instead of once a minute.

> **Unofficial fork**
> This project builds on [Technische-Alternative-CoE][original] by DeerMaximum (based on version 2.1.11). It is not
> affiliated with DeerMaximum or Technische Alternative. Please report problems with this version
> [here][issues] and not to the original project.

> **Beta**
> Create a backup of Home Assistant before you install this version. Receiving values is in use with a real C.M.I.
> Sending values from Home Assistant to the C.M.I. has only been tested in simulations so far.

## Differences to the original

- Values are fetched as soon as the C.M.I. sends them, at most once per second (configurable). As long as the
  connection to the add-on exists, nothing is polled.
- Channel numbers always match the numbers of the TA controller, even if channels in between are not sent.
- The address of the server and the shortest update interval can be changed in the options.
- Several bugs when sending values to the C.M.I. are fixed.

## Requirements

- The add-on [TA CoE Push Server][addon]. The integration also works with the [original add-on][originalAddon], but
  then it polls every second.
- Home Assistant with HACS

## Installation

This integration uses the same domain (`ta_coe`) as the original and replaces it. Both can not be installed at the
same time. Existing entities and send settings are kept.

1. If the original is installed with HACS, remove it in HACS. Do **not** delete the integration under
   "Settings" > "Devices & services", and do not restart Home Assistant yet.
2. Add this repository to HACS as a custom repository of the type "Integration":

   [![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=an-schwarz&repository=Technische-Alternative-CoE-Push&category=integration)
3. Download the integration and restart Home Assistant.
4. For a new setup: go to "Settings" > "Devices & services", add an integration and search for
   "Technische Alternative".
5. For an existing setup: open the options of the integration and enter the address of the push add-on,
   `http://b809f7e4-ta-coe-push:9000`.

## Configuration

The integration detects the add-on automatically, in which case only the CAN-ID is necessary.
To configure CoE on your C.M.I., follow [these](https://wiki.fhem.de/wiki/CanOverEthernet) instructions (German).
The CAN-ID is the one configured under point six in the *Konfigurieren des CMI* section.

If an external server is used, the IP and port of this server must be specified during setup.

### Receive values

New channels are added automatically as soon as they are received.

Home Assistant can only be as fast as the controller sends. Check the sending conditions of the CAN outputs: the
blocking time ("Blockierzeit") is 10 seconds by default and can be reduced to 1 second.

> When using CoE V2, scaling errors may occur as a new system is used to scale the values.
> In the case of such an error, please create an issue.

### Send values

You can configure the entities to be sent to the C.M.I. after the initial setup.
The values are transmitted on change and every 10 minutes.

The following domains are supported:

* sensor
* binary_sensor
* number
* input_number
* input_boolean

## License

MIT, see [LICENSE](LICENSE). Most of the code was written by DeerMaximum.

[taWebsite]: https://www.ta.co.at/
[original]: https://github.com/DeerMaximum/Technische-Alternative-CoE
[originalAddon]: https://github.com/DeerMaximum/ha-addons/tree/main/ta_coe
[addon]: https://github.com/an-schwarz/ha-addon-ta-coe-push
[issues]: https://github.com/an-schwarz/Technische-Alternative-CoE-Push/issues
[hacs]: https://hacs.xyz
[hacsbadge]: https://img.shields.io/badge/HACS-Custom-41BDF5.svg?style=for-the-badge
[releases-shield]: https://img.shields.io/github/v/release/an-schwarz/Technische-Alternative-CoE-Push.svg?include_prereleases&style=for-the-badge
[releases]: https://github.com/an-schwarz/Technische-Alternative-CoE-Push/releases

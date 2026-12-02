# Growatt SDM630 Passive Sniffer

A Home Assistant custom integration for observing the Modbus RTU exchange between a Growatt MID 15KTL3-XH and an Eastron SDM630 V3. It reads the existing USB RS485 capture stream. Raw TCP is also supported. The Growatt continues to initiate all fieldbus traffic. The integration disables serial flow control and never writes bytes to the serial port or TCP stream. Modbus write functions in diagnostics are observations of existing traffic.

## Installation

**Manual installation**

1. Copy the `custom_components/growatt_sdm_sniffer` directory to `<home-assistant-config>/custom_components/`.
2. Make the already-working USB adapter visible to Home Assistant. For a container or VM, pass the serial device through to that environment and give the Home Assistant process access to it. Close any other capture program using the same port.
3. Restart Home Assistant. Open **Settings → Devices & services → Add integration** and search for **Growatt SDM630 Passive Sniffer**.
4. Choose **USB serial**, then select or enter the path and the settings from your successful capture.

**Marketplace or HACS**

On Home Assistant 2026.11 and later, open **Settings → Marketplace → Add from link** and paste this GitHub repository URL. Connect GitHub if prompted. Open the repository in Marketplace, install it, and restart Home Assistant. [Marketplace instructions](https://www.home-assistant.io/integrations/marketplace/#custom-repositories)

On Home Assistant 2026.1 through 2026.10, add this GitHub repository under **HACS → Custom repositories** with category **Integration**. Download the integration and restart Home Assistant. [HACS instructions](https://hacs.dev/docs/faq/custom_repositories/)

Then add **Growatt SDM630 Passive Sniffer** under **Settings → Devices & services → Add integration**.

## Connect the capture adapter

For the existing USB setup, keep the working cabling and the existing Growatt-to-meter pair. A capture tap connects in parallel, with the adapter's differential A/B terminals on the same pair as Growatt and the meter. Follow the working polarity because A/B naming varies between manufacturers. Keep the tap short and preserve the existing termination and bias. Use a signal reference only as specified for the adapter and the existing RS485 installation. Connect the adapter's USB cable to the Home Assistant host.

Use a stable `/dev/serial/by-id/…` path where possible. `/dev/ttyUSB0` and `/dev/ttyACM0` also work when exposed to the host. This release uses the locally installed USB adapter supplied in the project brief ([adapter reference](https://www.amazon.de/dp/B0B87D9LNC)). The integration opens it exclusively, deasserts RTS and DTR and disables software and hardware flow control. Physical transmitter enable at power-up is determined by the adapter and driver.

For a **TCP** capture, connect the adapter as the same type of parallel tap. Configure it for transparent raw serial forwarding of both directions with its own serial settings matching the live bus. Enter its IP address and listening port in Home Assistant. Use a raw TCP listener that streams immediately upon connection. The integration sends no serial configuration, handshake payload, Modbus TCP header, or poll.

Two-wire half-duplex puts both transmitters on the same pair. A byte stream carries no physical transmitter label. The integration infers direction from frame structure and the outstanding request. A function 06 frame is initially marked `ambiguous_echo` because its reply is identical. If a capture only includes replies, the replies still appear in diagnostics with their payload, but the integration cannot assign read addresses. An adapter that filters one direction cannot provide paired measurements.

## Configuration

- **Connection** defaults to USB. The default serial settings are 9600 baud, no parity, one stop bit and eight data bits (8N1). Choose **Advanced settings** on the endpoint screen if your capture uses different serial settings. RTU requires eight-bit data for arbitrary byte values. The data bits control changes the physical serial capture setting and does not add support for Modbus ASCII.
- **Meter address** defaults to 2 in the Growatt preset. This filters the device and its measurements. Diagnostics retain observed traffic for other addresses.
- **Decoding mode** defaults to SDM630 measurements plus raw diagnostics. Raw mode exposes the register inventory without applying meter measurement definitions. Byte and word order default to most-significant first and can be set independently.
- **Unknown-register sensors** default to off. The default cap is 24, configurable up to 100. The cap applies to entities, while diagnostics keep the observed inventory. Sensor unique IDs are keyed by integration entry, slave, register table and protocol offset.
- **Stale timeout** defaults to 60 seconds. Measurements require a fresh, complete paired reply and become unavailable on timeout or disconnection. The integration never polls for readings that the inverter has not requested.
- **Debug logging and frame events** default to off. Open the integration's configuration options to change any setting. Changes reload the capture automatically.

## Inspect capture and discovered registers

**Capture status** reports whether the integration has recently paired traffic for the configured meter.

| State | Evidence |
| --- | --- |
| `paired` | A request and successful reply were associated recently |
| `requests_only` / `responses_only` | Only one direction has been inferred recently |
| `unpaired` | Both directions appear, with no recent successful pair |
| `no_matching_traffic` | Bytes are arriving, with no supported direction inferred for this address |
| `waiting_for_traffic` | The capture endpoint is open, with no recent bytes |
| `disconnected` | The endpoint is closed and the integration is retrying |

The link binary sensor reports whether the endpoint is open. If the link is up but capture is not paired, download diagnostics from the integration menu. Review the slave address, CRC errors, incomplete or unframed data, request timeouts and unpaired responses. Valid requests followed by short, unframed replies can indicate a serial settings mismatch. On the observed Growatt MID 15KTL3-XH setup, changing from 8E1 to 8N1 is appropriate because a separate capture verified CRC-valid traffic at 9600 8N1 with meter address 2. Existing entries keep their saved settings. Compare the configured serial parameters and device path with your working reader.

Diagnostics include the most recent 256 frame records and 128 matched successful transactions across addresses. Each includes the host UTC timestamp, full frame hex, CRC result, inferred direction, function, register range when known, wire words and any possible interpretations. A function 06 or 16 acknowledgement contains its echoed fields on the wire. The register words attributed to a successful write come from its matched request and appear in the transaction record. Recognized exception replies and incomplete, damaged or unsupported traffic also appear in the frame history. CRC errors count rejected chunks with a plausible frame length and bad CRC. Other unrecognizable or partial chunks are counted as incomplete or unframed. Session frame logs and counters reset on integration reload.

For a live view, enable **live frame events and verbose logging** in the integration options. In **Developer tools → Events**, listen for `growatt_sdm_sniffer_frame`. Each event contains the same frame details as the snapshot. Enable Home Assistant's integration debug log level if you also want a log file. The **Last received frame** diagnostic sensor is disabled by default. When enabled, its attributes contain the complete latest frame even if the state text is shortened.

The persistent register inventory includes query and successful response counts, average queries per second over the observed span, first and last query times, last response time, the latest wire words, and the last 16 changes for each word. It tracks all observed paired data even with automatic sensors disabled. Query counts include requests whose replies time out. Inventory is saved to Home Assistant storage periodically when it changes and flushed on unload. If unknown-register sensors are enabled, `Register 40001` can display `0x42F6` with integer and float interpretations in its attributes. A 32-bit interpretation combines words from the same observation only. Interpretations of unmapped data are candidates, not identified measurements. Diagnostics may contain meter readings and observed configuration payloads. Review before sharing.

## Register definitions and examples

The measurement table in `register_definitions.py` is a subset of Eastron's published **SDM630Modbus protocol V1.8** input map. It covers phase voltages, currents, active power, system active/apparent/reactive power, power factor, line-to-line voltages, frequency, and import/export/total energy where documented. These mappings are manufacturer-documented for the SDM630 Modbus family. A passive capture from a Growatt MID 15KTL3-XH and SDM630 V3 confirmed function 04 block reads at offset 0x0046 and both active energy counters. The sensors retain the Eastron labels. ShinePhone showed Eastron import (0x0048) as Reverse Active Energy and Eastron export (0x004A) as Positive Active Energy on that setup. Check which counter increases during known grid import before assigning the Energy dashboard sources. It assigns no measurement names to experimentally unverified registers. The polled offsets 0x0036 and 0x003A have no measurement definition in that table. They and other unmapped registers remain available as raw values. See the [Eastron SDM630 Modbus protocol](https://www.eastroneurope.com/images/uploads/products/protocol/SDM630_MODBUS_Protocol.pdf).

The protocol uses zero-based offsets. Input offset 0 is **30001** (function 04). Holding offset 0 is **40001** (function 03). The final two bytes are the CRC in low-byte-first order. The following is an illustrative exchange, not a capture from your inverter.

| Inferred direction | Hex | Decoding |
| --- | --- | --- |
| Growatt → meter | `01 04 00 00 00 02 71 CB` | Slave 1, input offset 0, two words |
| Meter → Growatt | `01 04 04 43 66 33 34 1B 38` | CRC valid, words `0x4366` and `0x3334`, mapped to approximately 230.2 V on L1 |

USB delivery timestamps and TCP packet boundaries do not preserve on-wire timing precisely. The parser combines function-specific lengths, CRC checks, request/reply correlation and host receive gaps. It tolerates fragmented or concatenated input and recovers after invalid bytes. It assumes one outstanding master transaction, with a one-second association timeout. Very delayed replies, dropped bytes, indistinguishable echoes, and CRC collisions can leave some frames unpaired or ambiguous. The raw diagnostics preserve this evidence. See the [Modbus serial line specification](https://www.modbus.org/file/secure/modbusoverserial.pdf).

## Tests

From the repository root, run `python -B -m unittest discover -s tests -v`. The tests cover framing, corruption, exception and write acknowledgement association, register interpretation and history, and receive-only transport behavior. To validate on your installation, select the same USB device and settings used for your successful capture, then check for `paired` and matching request and response hex in Home Assistant diagnostics.


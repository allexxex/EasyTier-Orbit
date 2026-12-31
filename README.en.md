# EasyTier Orbit

[简体中文](README.md) · [Downloads](https://github.com/allexxex/EasyTier-Orbit/releases) · [Join a room](#join-a-room) · [Host a server](#host-a-server) · [MIT license](LICENSE)

EasyTier Orbit lets you host virtual LANs for multiplayer games using [EasyTier](https://github.com/EasyTier/EasyTier). Players join by room number on Windows. Hosts run the web console and relays on their own Debian servers.

| Windows client | Web console |
| :--- | :--- |
| [![Two active rooms with separate virtual IP addresses, member counts, and latency readings](docs/images/orbit-windows.png)](docs/images/orbit-windows.png) | [![The room dashboard with separate subnets and a list of devices awaiting assignment](docs/images/orbit-web.png)](docs/images/orbit-web.png) |
| Connect to several rooms at once and disconnect from each independently. | Assign devices to rooms, set access rules, and manage relays. |

The screenshots show the Chinese interface with sample data. Select an image to enlarge it.

## Windows requirements

Starting with v0.11.10, **Setup** includes the WebView2 Evergreen x64 offline installer and runs it only if needed. The **portable ZIP** and the older v0.11.9 Lite installer require [WebView2 Evergreen x64](https://developer.microsoft.com/microsoft-edge/webview2/#download) to be installed separately.

Both downloads require [Visual C++ v14 x64](https://aka.ms/vc14/vc_redist.x64.exe). If prompted, install it from Microsoft and select **Retry**. For offline PCs, download it in advance.

[Windows 11 includes WebView2](https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution), and most Windows 10 PCs already have it. Customized, offline or managed systems may lack it. Windows version alone does not guarantee that the VC++ runtime is installed. If `VCRUNTIME140.dll` or `VCRUNTIME140_1.dll` is missing, install or repair the x64 runtime. Debian servers and relays need neither component.

## Join a room

1. Download the Windows x64 **installer** or **portable ZIP** from [Releases](https://github.com/allexxex/EasyTier-Orbit/releases). Check the file against the release's `SHA256SUMS`. The installer does not have an Authenticode signature.
2. Install the client or extract the entire ZIP. Allow administrator access to create the virtual network adapter. EasyTier and Wintun are bundled.
3. Add the device endpoint supplied by your host. If the server uses a self-signed certificate, confirm its full SHA-256 fingerprint with your host before trusting it.
4. Register your device, enter the room number and password if required, then use the other player's virtual IP address to connect in the game.

## Host a server

Use a Debian 13 x86_64 host with systemd, Python 3.11 or later, curl, and system CA certificates. Run the commands as root. Each command downloads a script from this repository and opens an interactive setup wizard.

### Set up the control server

Run this once for the network. The web console is included.

```bash
curl -fsSL --retry 3 https://raw.githubusercontent.com/allexxex/EasyTier-Orbit/main/scripts/install-orbit.sh -o /root/install-orbit.sh && bash /root/install-orbit.sh
```

Follow the prompts to choose the management and device ports. After the ready check passes, read `/etc/et-orbit/first-login.json` in a private terminal. Sign in as `admin`, change the initial password, and keep the file private.

### Add a relay

Create a relay in the web console and generate its configuration file or a one-time enrollment code. Run the following command on each relay host. A relay can share the control server.

```bash
curl -fsSL --retry 3 https://raw.githubusercontent.com/allexxex/EasyTier-Orbit/main/scripts/install-relay.sh -o /root/install-relay.sh && bash /root/install-relay.sh
```

After the relay comes online, create a room. Give players the **device endpoint** and the room number. The default ports are 11211/TCP for administration, 22020/TCP for devices, and 21010/TCP and UDP for relays. Use the ports selected during setup if they differ.

## Updates

The server owner controls updates for the control server and enrolled relays separately in the web console. On Windows, the application and the EasyTier core have separate update settings. Updating the application also replaces its bundled core. To receive preview builds, select the preview channel on each component you want to update.

[Migration guide in Chinese](README.md#已有设备升级) · [Report an issue](https://github.com/allexxex/EasyTier-Orbit/issues)

## License

EasyTier Orbit is an independent community project. Orbit's own code is licensed under the [MIT License](LICENSE). EasyTier, Wintun, and other third-party components retain their respective licenses. See [Releases](https://github.com/allexxex/EasyTier-Orbit/releases) for the corresponding EasyTier source archive and third-party notices.

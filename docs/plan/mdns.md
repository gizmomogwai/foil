# mDNS / Bonjour discovery plan

Goal
- Discover Foil server via Bonjour (_foil._tcp). Use only service instance name as host. Use fixed port 8080 for uploads.

UI behaviour
- Upload view shows label with indefinite progress while discovery running.
- When server found, label shows discovered name. List stays scrollable.

Implementation
- Use Network.framework NWBrowser in MdnsDiscoverer to browse for services.
- Expose discovery via Combine publisher or closure.
- Integrate into UploadBrowserModel: add @Published discoveredServerName: String?, start/stop browsing with view lifecycle.
- Update FoilFileUploader to accept optional serverHost and construct URL `http://<serverHost>:8080`.

Testing
- Manual verification on watch: discovery shows, name displayed, uploads succeed.


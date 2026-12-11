// Jazz's Snip Poster: the Mac app around the posting engine (engine/app.py).
// It runs the engine in the background, shows its dashboard in a native window,
// keeps a scissors icon in the menu bar so posting continues with the window closed,
// and turns the engine's notifications into real macOS notifications.
import AVFoundation
import Cocoa
import CryptoKit
import UserNotifications
import WebKit

let port = 8765
let baseURL = URL(string: "http://localhost:\(port)/")!
// name and login label come from Info.plist, so the same source builds Jazz's copy and the neutral "Snip Poster"
let appName = Bundle.main.object(forInfoDictionaryKey: "CFBundleName") as? String ?? "Snip Poster"
let background = NSColor(red: 12 / 255, green: 12 / 255, blue: 13 / 255, alpha: 1)
let loginLabel = Bundle.main.bundleIdentifier ?? "com.snipposter.app"

/// Serves snipthumb://t/?p=<video path> to the dashboard: a small JPEG of the video's first moments,
/// made once with AVFoundation and cached on disk, so the page never needs a live player per video.
final class ThumbnailHandler: NSObject, WKURLSchemeHandler {
    let cacheDir: URL
    let queue = DispatchQueue(label: "thumbnails", qos: .utility)
    var stopped = Set<ObjectIdentifier>()  // main thread only

    init(cacheDir: URL) {
        self.cacheDir = cacheDir
        try? FileManager.default.createDirectory(at: cacheDir, withIntermediateDirectories: true)
    }

    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        guard let url = task.request.url,
              let path = URLComponents(url: url, resolvingAgainstBaseURL: false)?
                .queryItems?.first(where: { $0.name == "p" })?.value else {
            task.didFailWithError(NSError(domain: "thumb", code: 1))
            return
        }
        let id = ObjectIdentifier(task)
        queue.async {
            let data = self.thumbnail(path)
            DispatchQueue.main.async {
                if self.stopped.remove(id) != nil { return }
                guard let data = data else {
                    task.didFailWithError(NSError(domain: "thumb", code: 2))
                    return
                }
                task.didReceive(URLResponse(url: url, mimeType: "image/jpeg", expectedContentLength: data.count, textEncodingName: nil))
                task.didReceive(data)
                task.didFinish()
            }
        }
    }

    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {
        stopped.insert(ObjectIdentifier(task))
    }

    func thumbnail(_ path: String) -> Data? {
        let mtime = (try? FileManager.default.attributesOfItem(atPath: path)[.modificationDate] as? Date)?
            .timeIntervalSince1970 ?? 0
        let key = Insecure.MD5.hash(data: Data("\(path)|\(mtime)".utf8)).map { String(format: "%02x", $0) }.joined()
        let file = cacheDir.appendingPathComponent(key + ".jpg")
        if let cached = try? Data(contentsOf: file) { return cached }
        let gen = AVAssetImageGenerator(asset: AVURLAsset(url: URL(fileURLWithPath: path)))
        gen.appliesPreferredTrackTransform = true
        gen.maximumSize = CGSize(width: 240, height: 426)
        guard let image = try? gen.copyCGImage(at: CMTime(seconds: 0.5, preferredTimescale: 600), actualTime: nil),
              let jpeg = NSBitmapImageRep(cgImage: image).representation(using: .jpeg, properties: [.compressionFactor: 0.75])
        else { return nil }
        try? jpeg.write(to: file)
        return jpeg
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuDelegate,
    WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, UNUserNotificationCenterDelegate {

    var window: NSWindow!
    var web: WKWebView?  // only while the window is open: closing it frees the page's memory
    lazy var thumbnails = ThumbnailHandler(cacheDir: dataDir.appendingPathComponent("thumbnails"))
    var loginItem = NSMenuItem(title: "Start at Login", action: #selector(toggleLoginItem), keyEquivalent: "")
    var server: Process?
    var statusItem: NSStatusItem!
    var statusLine = NSMenuItem(title: "Starting…", action: nil, keyEquivalent: "")
    var pauseItem = NSMenuItem(title: "Pause posting", action: #selector(togglePause), keyEquivalent: "")
    var quitting = false
    var paused = false
    var restarts = 0

    lazy var dataDir: URL = {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent(appName)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }()

    // MARK: launch

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMainMenu()
        buildStatusItem()
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
        setUpLoginItem()
        startServer()
        buildWindow()
        Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in self?.poll() }
        if CommandLine.arguments.contains("--background") {
            NSApp.setActivationPolicy(.accessory)  // started at login: menu bar only
        } else {
            showWindow()
        }
    }

    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        showWindow()
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { false }

    func applicationWillTerminate(_ note: Notification) {
        quitting = true
        server?.terminate()
    }

    // MARK: engine

    func startServer() {
        guard let res = Bundle.main.resourceURL else { return }
        let engine = res.appendingPathComponent("engine")
        // the app carries its own Python, so it runs on Macs without developer tools
        let bundled = res.appendingPathComponent("python/bin/python3")
        let python = FileManager.default.isExecutableFile(atPath: bundled.path) ? bundled : URL(fileURLWithPath: "/usr/bin/python3")
        let p = Process()
        p.executableURL = python
        // -s -E: ignore any Python settings on this Mac; -B: never write into the (signed) app bundle
        p.arguments = ["-s", "-E", "-B", engine.appendingPathComponent("app.py").path]
        p.currentDirectoryURL = engine
        var env = ProcessInfo.processInfo.environment
        env["SNIP_POSTER_NATIVE"] = "1"
        env["SNIP_POSTER_DATA"] = dataDir.path
        env["SNIP_POSTER_PORT"] = String(port)
        p.environment = env
        let logURL = dataDir.appendingPathComponent("app.log")
        if !FileManager.default.fileExists(atPath: logURL.path) {
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
        }
        if let log = try? FileHandle(forWritingTo: logURL) {
            log.seekToEndOfFile()
            p.standardOutput = log
            p.standardError = log
        }
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self, !self.quitting else { return }
                self.restarts += 1
                self.statusLine.title = "Engine stopped, restarting…"
                // back off if it keeps failing (e.g. the port is taken)
                DispatchQueue.main.asyncAfter(deadline: .now() + (self.restarts > 5 ? 30 : 3)) { self.startServer() }
            }
        }
        do {
            try p.run()
            server = p
        } catch {
            statusLine.title = "Couldn't start the engine: \(error.localizedDescription)"
        }
    }

    func waitForServer(tries: Int) {
        request("api/state") { [weak self] data in
            guard let self = self else { return }
            if data != nil {
                self.restarts = 0
                self.web?.load(URLRequest(url: baseURL))
            } else if tries < 100 {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { self.waitForServer(tries: tries + 1) }
            }
        }
    }

    /// GET (or POST with a JSON body) to the engine; calls back on the main thread with the body, or nil on failure.
    func request(_ path: String, post body: [String: Any]? = nil, done: @escaping (Data?) -> Void) {
        var req = URLRequest(url: baseURL.appendingPathComponent(path), timeoutInterval: 10)
        if let body = body {
            req.httpMethod = "POST"
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.setValue("1", forHTTPHeaderField: "X-Snip-Poster")
            req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        }
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            let ok = (resp as? HTTPURLResponse).map { $0.statusCode < 500 } ?? false
            DispatchQueue.main.async { done(ok ? data : nil) }
        }.resume()
    }

    func json(_ data: Data?) -> [String: Any]? {
        data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
    }

    // MARK: polling: notifications and the menu bar

    func poll() {
        request("api/notifications") { [weak self] data in
            for n in (self?.json(data)?["notifications"] as? [[String: Any]]) ?? [] {
                self?.notify(title: n["title"] as? String ?? appName, body: n["body"] as? String ?? "")
            }
        }
        request("api/state") { [weak self] data in
            guard let self = self, let s = self.json(data) else { return }
            let settings = s["settings"] as? [String: Any] ?? [:]
            self.paused = settings["paused"] as? Bool ?? false
            let waiting = s["waiting"] as? Int ?? 0
            let queued = s["queued"] as? Int ?? 0
            let sent = s["sent_today"] as? Int ?? 0
            let upcoming = s["upcoming"] as? [String] ?? []
            var line = "\(sent) posted today · \(queued) queued"
            if self.paused {
                line = "Paused · " + line
            } else if let next = upcoming.first, let when = self.clock(next) {
                line += " · next \(when)"
            }
            if waiting > 0 { line = "\(waiting) waiting for you · " + line }
            self.statusLine.title = line
            self.pauseItem.title = self.paused ? "Resume posting" : "Pause posting"
            self.statusItem.button?.title = waiting > 0 ? " \(waiting)" : ""
        }
    }

    func clock(_ iso: String) -> String? {
        let parse = DateFormatter()
        parse.locale = Locale(identifier: "en_US_POSIX")
        parse.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        guard let date = parse.date(from: iso) else { return nil }
        let show = DateFormatter()
        show.timeStyle = .short
        return show.string(from: date)
    }

    /// Shows a macOS notification as Jazz's Snip Poster. If macOS won't take it (not allowed yet, or it
    /// refuses an app without an Apple developer signature), falls back to a standard script notification
    /// so nothing is missed. `done` gets a short description of what happened.
    func notify(title: String, body: String, done: ((String) -> Void)? = nil) {
        let center = UNUserNotificationCenter.current()
        center.getNotificationSettings { [weak self] settings in
            guard let self = self else { return }
            let status: String
            switch settings.authorizationStatus {
            case .authorized: status = "allowed"
            case .provisional: status = "allowed quietly"
            case .denied: status = "turned off"
            case .notDetermined: status = "not asked yet"
            default: status = "unknown"
            }
            guard settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional else {
                if settings.authorizationStatus == .notDetermined {
                    center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
                }
                self.fallbackNotify(title: title, body: body)
                self.appendLog("notification: macOS says \(status); used the standard notification instead")
                DispatchQueue.main.async { done?("macOS says notifications for this app are \(status), so it used a standard notification instead.") }
                return
            }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = body
            content.sound = .default
            center.add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)) { error in
                if let error = error {
                    self.fallbackNotify(title: title, body: body)
                    self.appendLog("notification: refused (\(error.localizedDescription)); used the standard notification instead")
                    DispatchQueue.main.async { done?("macOS refused it (\(error.localizedDescription)), so it used a standard notification instead.") }
                } else {
                    self.appendLog("notification: delivered (\(status))")
                    DispatchQueue.main.async { done?("Delivered as \(appName) (notifications \(status)).") }
                }
            }
        }
    }

    func fallbackNotify(title: String, body: String) {
        func quoted(_ s: String) -> String {
            "\"" + s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\""
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        p.arguments = ["-e", "display notification \(quoted(body)) with title \(quoted(title)) sound name \"Glass\""]
        try? p.run()
    }

    func appendLog(_ line: String) {
        let stamp = ISO8601DateFormatter().string(from: Date())
        guard let data = "[\(stamp)] app: \(line)\n".data(using: .utf8),
              let log = try? FileHandle(forWritingTo: dataDir.appendingPathComponent("app.log")) else { return }
        log.seekToEndOfFile()
        log.write(data)
        try? log.close()
    }

    func userNotificationCenter(_ c: UNUserNotificationCenter, willPresent n: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list, .sound])  // show them even while the window is in front
    }

    func userNotificationCenter(_ c: UNUserNotificationCenter, didReceive r: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        showWindow()
        done()
    }

    // MARK: window

    func makeWebView() -> WKWebView {
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "snip")
        config.setURLSchemeHandler(thumbnails, forURLScheme: "snipthumb")
        config.websiteDataStore = .nonPersistent()  // no disk cache of pages or videos
        let wv = WKWebView(frame: .zero, configuration: config)
        wv.navigationDelegate = self
        wv.uiDelegate = self
        wv.setValue(false, forKey: "drawsBackground")  // dark window shows through while loading
        return wv
    }

    func buildWindow() {
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = appName
        window.titlebarAppearsTransparent = true
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = background
        window.minSize = NSSize(width: 860, height: 600)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("SnipPosterMain")
    }

    @objc func showWindow() {
        if web == nil {
            let wv = makeWebView()
            web = wv
            window.contentView = wv
            waitForServer(tries: 0)
        }
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func windowWillClose(_ note: Notification) {
        // drop the page entirely; the engine keeps posting and the menu bar stays
        web?.configuration.userContentController.removeScriptMessageHandler(forName: "snip")
        web?.stopLoading()
        window.contentView = NSView()
        web = nil
        NSApp.setActivationPolicy(.accessory)
    }

    // keep TikTok sign-in and other web links in the real browser
    func webView(_ wv: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, let host = url.host, host != "localhost", host != "127.0.0.1" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ wv: WKWebView, createWebViewWith c: WKWebViewConfiguration, for action: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    func webView(_ wv: WKWebView, didFail nav: WKNavigation!, withError error: Error) { retryLoad() }
    func webView(_ wv: WKWebView, didFailProvisionalNavigation nav: WKNavigation!, withError error: Error) { retryLoad() }

    func retryLoad() {
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
            if self?.web != nil { self?.waitForServer(tries: 0) }
        }
    }

    func webView(_ wv: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler done: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.beginSheetModal(for: window) { _ in done() }
    }

    func webView(_ wv: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler done: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { r in done(r == .alertFirstButtonReturn) }
    }

    // the page asks for native things through window.webkit.messageHandlers.snip
    func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], body["action"] as? String == "pickFolder" else { return }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Post from this folder"
        panel.message = "Choose a folder that Lyric Snips Pro saves videos to"
        panel.directoryURL = FileManager.default.urls(for: .desktopDirectory, in: .userDomainMask).first
        panel.beginSheetModal(for: window) { [weak self] r in
            guard r == .OK, let path = panel.url?.path,
                  let arg = try? JSONSerialization.data(withJSONObject: [path]),
                  let list = String(data: arg, encoding: .utf8) else { return }
            self?.web?.evaluateJavaScript("window.snipFolderPicked(\(list)[0])")
        }
    }

    // MARK: menus

    func buildStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let img = NSImage(systemSymbolName: "scissors", accessibilityDescription: appName)
        img?.isTemplate = true
        statusItem.button?.image = img
        statusItem.button?.imagePosition = .imageLeading
        let menu = NSMenu()
        statusLine.isEnabled = false
        menu.addItem(statusLine)
        menu.addItem(.separator())
        menu.addItem(withTitle: "Open \(appName)", action: #selector(showWindow), keyEquivalent: "")
        menu.addItem(withTitle: "Post newest now", action: #selector(postNow), keyEquivalent: "")
        menu.addItem(pauseItem)
        menu.addItem(.separator())
        menu.addItem(loginItem)
        menu.addItem(withTitle: "Send Test Notification", action: #selector(testNotification), keyEquivalent: "")
        menu.addItem(withTitle: "Quit \(appName)", action: #selector(quit), keyEquivalent: "")
        for item in menu.items where item.action != nil { item.target = self }
        menu.delegate = self
        statusItem.menu = menu
    }

    func menuWillOpen(_ menu: NSMenu) { poll() }

    @objc func postNow() {
        request("api/post-now", post: [:]) { [weak self] data in
            let j = self?.json(data)
            let msg = (j?["message"] as? String) ?? (j?["error"] as? String) ?? "Couldn't reach the engine."
            self?.notify(title: appName, body: msg)
            self?.web?.reload()
        }
    }

    @objc func togglePause() {
        request("api/settings", post: ["paused": !paused]) { [weak self] _ in
            self?.poll()
            self?.web?.reload()
        }
    }

    @objc func quit() {
        let alert = NSAlert()
        alert.messageText = "Quit \(appName)?"
        alert.informativeText = "Scheduled posts stop until you open it again. To keep posting, just close the window: it stays in the menu bar."
        alert.addButton(withTitle: "Quit")
        alert.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        if alert.runModal() == .alertFirstButtonReturn { NSApp.terminate(nil) }
    }

    @objc func reload() { web?.reload() }

    // MARK: start at login (a per-user launch agent pointing at wherever this copy of the app lives)

    var loginPlist: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(loginLabel).plist")
    }

    func setUpLoginItem() {
        let chosen = UserDefaults.standard.object(forKey: "startAtLogin") as? Bool
        // on by default; rewrite it if the app was moved or this is a new Mac
        if chosen ?? true { writeLoginPlist() }
        if chosen == nil { UserDefaults.standard.set(true, forKey: "startAtLogin") }
        loginItem.state = FileManager.default.fileExists(atPath: loginPlist.path) ? .on : .off
    }

    func writeLoginPlist() {
        let plist: [String: Any] = [
            "Label": loginLabel,
            "ProgramArguments": ["/usr/bin/open", "-g", "-a", Bundle.main.bundlePath, "--args", "--background"],
            "RunAtLoad": true,
        ]
        try? FileManager.default.createDirectory(at: loginPlist.deletingLastPathComponent(), withIntermediateDirectories: true)
        if let data = try? PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0),
           (try? Data(contentsOf: loginPlist)) != data {
            try? data.write(to: loginPlist)  // launchd picks it up at the next login
        }
    }

    @objc func toggleLoginItem() {
        let on = loginItem.state != .on
        UserDefaults.standard.set(on, forKey: "startAtLogin")
        if on {
            writeLoginPlist()
        } else {
            try? FileManager.default.removeItem(at: loginPlist)
        }
        loginItem.state = on ? .on : .off
    }

    @objc func testNotification() {
        notify(title: "Snip Poster ✂︎✨", body: "Notifications are working. You'll see one like this when it's time to post.") { result in
            let alert = NSAlert()
            alert.messageText = "Test notification sent"
            alert.informativeText = result + "\n\nDidn't see it? Check that a Focus mode (moon icon in Control Center) isn't on, and that System Settings → Notifications allows \(appName) (or Script Editor, for standard notifications)."
            NSApp.activate(ignoringOtherApps: true)
            alert.runModal()
        }
    }

    func buildMainMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About \(appName)", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Send Test Notification", action: #selector(testNotification), keyEquivalent: "").target = self
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide \(appName)", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(.separator())
        let q = appMenu.addItem(withTitle: "Quit \(appName)", action: #selector(quit), keyEquivalent: "q")
        q.target = self
        appItem.submenu = appMenu
        main.addItem(appItem)

        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)

        let viewItem = NSMenuItem()
        let view = NSMenu(title: "View")
        view.addItem(withTitle: "Reload", action: #selector(reload), keyEquivalent: "r").target = self
        viewItem.submenu = view
        main.addItem(viewItem)

        let winItem = NSMenuItem()
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        main.addItem(winItem)
        NSApp.windowsMenu = win
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()

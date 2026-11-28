#import <Carbon/Carbon.h>
#import <Cocoa/Cocoa.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <WebKit/WebKit.h>
#import <QuartzCore/QuartzCore.h>
#include <math.h>

static NSString *const kCardOrigin = @"desktopCardOrigin";
static const CGFloat kDesktopCardSize = 172;
static const CGFloat kDesktopCardRadius = 22;
static NSString *const kServerBase = @"http://127.0.0.1:18765";

static void postEndpoint(NSString *path) {
    NSString *urlStr = [NSString stringWithFormat:@"%@%@", kServerBase, path];
    NSURL *url = [NSURL URLWithString:urlStr];
    if (!url) return;

    NSMutableURLRequest *req = [NSMutableURLRequest requestWithURL:url];
    req.HTTPMethod = @"POST";
    req.timeoutInterval = 3.0;
    [req setValue:@"application/json" forHTTPHeaderField:@"Content-Type"];
    req.HTTPBody = [@"{}" dataUsingEncoding:NSUTF8StringEncoding];

    NSURLSessionDataTask *task = [[NSURLSession sharedSession]
        dataTaskWithRequest:req
          completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {}];
    [task resume];
}

static OSStatus hotKeyHandler(EventHandlerCallRef nextHandler, EventRef theEvent, void *userData) {
    EventHotKeyID hkID;
    OSStatus status = GetEventParameter(theEvent, kEventParamDirectObject, typeEventHotKeyID,
                                        NULL, sizeof(hkID), NULL, &hkID);
    if (status != noErr) return status;
    @autoreleasepool {
        if (hkID.id == 1) {
            postEndpoint(@"/api/hotkey/play");
        } else if (hkID.id == 2) {
            postEndpoint(@"/api/hotkey/toggle_pause");
        } else if (hkID.id == 3) {
            postEndpoint(@"/api/hotkey/replay");
        } else if (hkID.id == 4) {
            postEndpoint(@"/api/hotkey/clipboard");
        }
    }
    return noErr;
}

@interface DesktopCardPanel : NSPanel
@property (nonatomic, strong) NSEvent *pendingMouseDown;
@property (nonatomic) NSPoint startMouse;
@property (nonatomic) NSPoint startOrigin;
@property (nonatomic) BOOL dragging;
@end

@implementation DesktopCardPanel
- (BOOL)canBecomeKeyWindow { return YES; }

- (void)sendEvent:(NSEvent *)event {
    switch (event.type) {
        case NSEventTypeLeftMouseDown:
            // Wait for a drag or release before submitting the press to WebKit.
            self.pendingMouseDown = event;
            self.startMouse = [self convertPointToScreen:event.locationInWindow];
            self.startOrigin = self.frame.origin;
            self.dragging = NO;
            return;
        case NSEventTypeLeftMouseDragged:
            if (self.pendingMouseDown) {
                NSPoint mouse = [self convertPointToScreen:event.locationInWindow];
                CGFloat dx = mouse.x - self.startMouse.x;
                CGFloat dy = mouse.y - self.startMouse.y;
                if (self.dragging || hypot(dx, dy) >= 4) {
                    self.dragging = YES;
                    [self setFrameOrigin:NSMakePoint(self.startOrigin.x + dx, self.startOrigin.y + dy)];
                }
                return;
            }
            break;
        case NSEventTypeLeftMouseUp:
            if (self.pendingMouseDown) {
                NSEvent *mouseDown = self.pendingMouseDown;
                self.pendingMouseDown = nil;
                if (self.dragging) {
                    self.dragging = NO;
                    [self saveDraggedPosition];
                } else {
                    [super sendEvent:mouseDown];
                    [super sendEvent:event];
                }
                return;
            }
            break;
        default:
            break;
    }
    [super sendEvent:event];
}

- (void)saveDraggedPosition {
    NSScreen *screen = self.screen;
    if (!screen) return;
    NSRect bounds = screen.visibleFrame;
    NSRect frame = self.frame;
    NSPoint origin = NSMakePoint(
        MAX(NSMinX(bounds), MIN(NSMaxX(bounds) - NSWidth(frame), NSMinX(frame))),
        MAX(NSMinY(bounds), MIN(NSMaxY(bounds) - NSHeight(frame), NSMinY(frame))));
    [self setFrameOrigin:origin];
    [NSUserDefaults.standardUserDefaults setObject:NSStringFromPoint(origin) forKey:kCardOrigin];
}
@end

@interface VoiceReaderDelegate : NSObject <NSApplicationDelegate, NSWindowDelegate, WKScriptMessageHandler>
@property (nonatomic, strong) NSWindow *window;
@property (nonatomic, strong) WKWebView *webView;
@property (nonatomic, strong) DesktopCardPanel *cardPanel;
@property (nonatomic) BOOL pinAfterFullScreen;
@property (nonatomic) BOOL switchingWindows;
@property (nonatomic, strong) dispatch_source_t terminationSignal;
@property (nonatomic, strong) NSStatusItem *statusItem;
@property (nonatomic, strong) NSTask *backendTask;
@end

@implementation VoiceReaderDelegate

- (void)setupMainMenu {
    NSMenu *mainMenu = [[NSMenu alloc] init];

    // App 菜单
    NSMenuItem *appItem = [[NSMenuItem alloc] init];
    [mainMenu addItem:appItem];
    NSMenu *appMenu = [[NSMenu alloc] init];
    [appMenu addItemWithTitle:@"隐藏 VoiceReader" action:@selector(hide:) keyEquivalent:@"h"];
    [appMenu addItem:[NSMenuItem separatorItem]];
    [appMenu addItemWithTitle:@"退出 VoiceReader" action:@selector(terminate:) keyEquivalent:@"q"];
    [appItem setSubmenu:appMenu];

    // Edit 菜单（保证 WKWebView 内 ⌘C/⌘V/⌘X/⌘A/⌘Z 原生可用）
    NSMenuItem *editItem = [[NSMenuItem alloc] init];
    [mainMenu addItem:editItem];
    NSMenu *editMenu = [[NSMenu alloc] initWithTitle:@"编辑"];
    [editMenu addItemWithTitle:@"撤销" action:@selector(undo:) keyEquivalent:@"z"];
    [editMenu addItemWithTitle:@"重做" action:@selector(redo:) keyEquivalent:@"Z"];
    [editMenu addItem:[NSMenuItem separatorItem]];
    [editMenu addItemWithTitle:@"剪切" action:@selector(cut:) keyEquivalent:@"x"];
    [editMenu addItemWithTitle:@"拷贝" action:@selector(copy:) keyEquivalent:@"c"];
    [editMenu addItemWithTitle:@"粘贴" action:@selector(paste:) keyEquivalent:@"v"];
    [editMenu addItemWithTitle:@"全选" action:@selector(selectAll:) keyEquivalent:@"a"];
    [editItem setSubmenu:editMenu];

    [NSApp setMainMenu:mainMenu];
}

- (void)setupStatusBar {
    self.statusItem = [[NSStatusBar systemStatusBar] statusItemWithLength:NSVariableStatusItemLength];
    if (@available(macOS 11.0, *)) {
        NSImage *img = [NSImage imageWithSystemSymbolName:@"waveform" accessibilityDescription:@"VoiceReader"];
        [img setTemplate:YES];
        self.statusItem.button.image = img;
    } else {
        self.statusItem.button.title = @"VR";
    }

    NSMenu *menu = [[NSMenu alloc] init];
    [menu addItemWithTitle:@"展开完整窗口" action:@selector(showMainWindow:) keyEquivalent:@""];
    [menu addItem:[NSMenuItem separatorItem]];
    [menu addItemWithTitle:@"朗读 / 断点续读 (⌥A)" action:@selector(menuPlay:) keyEquivalent:@""];
    [menu addItemWithTitle:@"暂停 / 继续 (⌥S)" action:@selector(menuPause:) keyEquivalent:@""];
    [menu addItemWithTitle:@"从头重新朗读 (⌥D)" action:@selector(menuReplay:) keyEquivalent:@""];
    [menu addItemWithTitle:@"导入粘贴并朗读 (⌥F)" action:@selector(menuClipboard:) keyEquivalent:@""];
    [menu addItem:[NSMenuItem separatorItem]];
    [menu addItemWithTitle:@"退出 VoiceReader" action:@selector(terminate:) keyEquivalent:@"q"];
    self.statusItem.menu = menu;
}

- (void)registerGlobalHotkeys {
    EventTypeSpec eventType;
    eventType.eventClass = kEventClassKeyboard;
    eventType.eventKind = kEventHotKeyPressed;
    InstallApplicationEventHandler(&hotKeyHandler, 1, &eventType, NULL, NULL);

    EventHotKeyRef hk1 = NULL, hk2 = NULL, hk3 = NULL, hk4 = NULL;
    UInt32 mod = optionKey;
    EventHotKeyID id1 = { 'VCRD', 1 };
    EventHotKeyID id2 = { 'VCRD', 2 };
    EventHotKeyID id3 = { 'VCRD', 3 };
    EventHotKeyID id4 = { 'VCRD', 4 };

    RegisterEventHotKey(kVK_ANSI_A, mod, id1, GetApplicationEventTarget(), 0, &hk1);
    RegisterEventHotKey(kVK_ANSI_S, mod, id2, GetApplicationEventTarget(), 0, &hk2);
    RegisterEventHotKey(kVK_ANSI_D, mod, id3, GetApplicationEventTarget(), 0, &hk3);
    RegisterEventHotKey(kVK_ANSI_F, mod, id4, GetApplicationEventTarget(), 0, &hk4);
}

- (BOOL)isBackendRunning {
    NSURL *url = [NSURL URLWithString:[NSString stringWithFormat:@"%@/api/health", kServerBase]];
    NSMutableURLRequest *req = [NSMutableURLRequest requestWithURL:url];
    req.timeoutInterval = 0.6;
    dispatch_semaphore_t sem = dispatch_semaphore_create(0);
    __block BOOL ok = NO;
    [[[NSURLSession sharedSession] dataTaskWithRequest:req completionHandler:^(NSData *d, NSURLResponse *r, NSError *e) {
        if (!e && [(NSHTTPURLResponse *)r statusCode] == 200 && d.length > 0) {
            id payload = [NSJSONSerialization JSONObjectWithData:d options:0 error:NULL];
            ok = [payload isKindOfClass:NSDictionary.class] && [payload[@"app"] isEqual:@"VoiceReader"];
        }
        dispatch_semaphore_signal(sem);
    }] resume];
    dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.8 * NSEC_PER_SEC)));
    return ok;
}

- (BOOL)ensureBackendRunning {
    if ([self isBackendRunning]) return YES;

    NSString *resDir = [[NSBundle mainBundle] resourcePath];
    NSString *serverPath = [resDir stringByAppendingPathComponent:@"backend/server.py"];
    NSFileManager *files = [NSFileManager defaultManager];
    NSURL *support = [[files URLsForDirectory:NSApplicationSupportDirectory inDomains:NSUserDomainMask] firstObject];
    NSString *dataOverride = NSProcessInfo.processInfo.environment[@"VOICEREADER_DATA_DIR"];
    NSURL *data = dataOverride.length ? [NSURL fileURLWithPath:dataOverride isDirectory:YES] :
                                       [support URLByAppendingPathComponent:@"VoiceReader" isDirectory:YES];
    NSString *runtimePath = [resDir stringByAppendingPathComponent:@"runtime/VoiceReaderBackend"];
    BOOL bundled = [files isExecutableFileAtPath:runtimePath];
    NSURL *executable = bundled ? [NSURL fileURLWithPath:runtimePath] :
                                  [data URLByAppendingPathComponent:@"venv/bin/python3"];
    if (![files isExecutableFileAtPath:executable.path]) return NO;

    NSTask *task = [[NSTask alloc] init];
    task.executableURL = executable;
    task.arguments = bundled ? @[] : @[@"-B", serverPath];
    task.standardOutput = [NSFileHandle fileHandleWithNullDevice];
    task.standardError = [NSFileHandle fileHandleWithNullDevice];
    NSError *error = nil;
    if (![task launchAndReturnError:&error]) {
        NSLog(@"VoiceReader backend launch failed: %@", error);
        return NO;
    }
    self.backendTask = task;

    for (int i = 0; i < 20 && task.running; i++) {
        if ([self isBackendRunning]) return YES;
        [NSThread sleepForTimeInterval:0.12];
    }
    return NO;
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    signal(SIGTERM, SIG_IGN);
    self.terminationSignal = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, dispatch_get_main_queue());
    dispatch_source_set_event_handler(self.terminationSignal, ^{ [NSApp terminate:nil]; });
    dispatch_resume(self.terminationSignal);

    [self setupMainMenu];
    [self setupStatusBar];
    [self registerGlobalHotkeys];
    BOOL backendReady = [self ensureBackendRunning];

    NSRect frame = NSMakeRect(0, 0, 590, 760);
    NSWindowStyleMask style = NSWindowStyleMaskTitled
                            | NSWindowStyleMaskClosable
                            | NSWindowStyleMaskMiniaturizable
                            | NSWindowStyleMaskResizable;

    self.window = [[NSWindow alloc] initWithContentRect:frame
                                              styleMask:style
                                                backing:NSBackingStoreBuffered
                                                  defer:NO];
    self.window.title = @"VoiceReader";
    self.window.contentMinSize = NSMakeSize(420, 560);
    self.window.collectionBehavior = NSWindowCollectionBehaviorFullScreenPrimary;
    self.window.delegate = self;
    [self.window center];

    WKWebViewConfiguration *cfg = [[WKWebViewConfiguration alloc] init];
    [cfg.userContentController addScriptMessageHandler:self name:@"nativeApp"];

    NSRect webFrame = self.window.contentView.bounds;
    self.webView = [[WKWebView alloc] initWithFrame:webFrame configuration:cfg];
    self.webView.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    [self.webView setValue:@(NO) forKey:@"drawsBackground"];
    self.webView.underPageBackgroundColor = NSColor.clearColor;
    [self.window.contentView addSubview:self.webView];

    NSURL *url = [NSURL URLWithString:kServerBase];
    if (backendReady) {
        [self.webView loadRequest:[NSURLRequest requestWithURL:url]];
    } else {
        [self.webView loadHTMLString:@"<!doctype html><meta charset=utf-8><p style='font:16px -apple-system;padding:24px'>无法连接 VoiceReader 服务。请检查端口 18765，或重新运行 scripts/install.sh 修复 Python 环境。</p>" baseURL:nil];
    }

    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
}

- (void)applicationWillTerminate:(NSNotification *)notification {
    if (self.backendTask.running) {
        [self.backendTask terminate];
        [self.backendTask waitUntilExit];
    }
}

- (BOOL)windowShouldClose:(NSWindow *)sender {
    // 关闭窗口时隐藏到 Dock / 菜单栏，不中断后台朗读与全局快捷键
    [sender orderOut:nil];
    return NO;
}

- (BOOL)applicationShouldHandleReopen:(NSApplication *)sender hasVisibleWindows:(BOOL)flag {
    [self showMainWindow:nil];
    return YES;
}

- (void)sendVoiceImportResult:(NSDictionary *)result {
    [self.webView callAsyncJavaScript:@"window.receiveVoiceImport(result)"
                            arguments:@{@"result": result} inFrame:nil
                      inContentWorld:WKContentWorld.pageWorld completionHandler:nil];
}

- (void)pickSpeechModel {
    NSOpenPanel *panel = [NSOpenPanel openPanel];
    panel.message = @"选择 Piper 的 .onnx 模型。请将对应 .onnx.json 放在同一目录。";
    panel.prompt = @"导入";
    UTType *modelType = [UTType typeWithFilenameExtension:@"onnx" conformingToType:UTTypeData];
    panel.allowedContentTypes = modelType ? @[modelType] : @[];
    panel.allowsMultipleSelection = NO;
    panel.canChooseDirectories = NO;
    [panel beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse result) {
        if (result != NSModalResponseOK || !panel.URL.path) {
            [self sendVoiceImportResult:@{}];
            return;
        }
        NSURL *url = [NSURL URLWithString:[kServerBase stringByAppendingString:@"/api/speech/import"]];
        NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:url];
        request.HTTPMethod = @"POST";
        request.timeoutInterval = 120;
        [request setValue:@"application/json" forHTTPHeaderField:@"Content-Type"];
        request.HTTPBody = [NSJSONSerialization dataWithJSONObject:@{@"path": panel.URL.path} options:0 error:nil];
        [[[NSURLSession sharedSession] dataTaskWithRequest:request
                                       completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
            id payload = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
            NSDictionary *result = [payload isKindOfClass:NSDictionary.class] ? payload : @{@"error": @"语音包导入失败，请重试。"};
            dispatch_async(dispatch_get_main_queue(), ^{ [self sendVoiceImportResult:result]; });
        }] resume];
    }];
}

- (void)userContentController:(WKUserContentController *)userContentController
      didReceiveScriptMessage:(WKScriptMessage *)message {
    WKSecurityOrigin *origin = message.frameInfo.securityOrigin;
    if (message.webView != self.webView || !message.frameInfo.isMainFrame ||
        ![origin.host isEqualToString:@"127.0.0.1"] || origin.port != 18765 ||
        ![origin.protocol isEqualToString:@"http"] ||
        ![message.body isKindOfClass:[NSDictionary class]]) return;

    NSDictionary *dict = message.body;
    NSString *action = dict[@"action"];
    if ([action isEqualToString:@"showDesktopCard"]) {
        if (self.window.styleMask & NSWindowStyleMaskFullScreen) {
            self.pinAfterFullScreen = YES;
            [self.window toggleFullScreen:nil];
        } else {
            [self showDesktopCard];
        }
    } else if ([action isEqualToString:@"copyText"] && [dict[@"value"] isKindOfClass:NSString.class]) {
        NSPasteboard *pasteboard = NSPasteboard.generalPasteboard;
        [pasteboard clearContents];
        [pasteboard setString:dict[@"value"] forType:NSPasteboardTypeString];
    } else if ([action isEqualToString:@"pickSpeechModel"]) {
        [self pickSpeechModel];
    } else if ([action isEqualToString:@"openVoiceHelp"] && [dict[@"value"] isEqual:@"piper"]) {
        [NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:@"https://pypi.org/project/piper-tts/#files"]];
    } else if ([action isEqualToString:@"openWebsiteAuthorization"] && [dict[@"value"] isKindOfClass:NSString.class]) {
        NSURLComponents *link = [NSURLComponents componentsWithString:dict[@"value"]];
        if ([link.scheme isEqualToString:@"https"] && link.host.length && !link.user && !link.password && link.URL) {
            [NSWorkspace.sharedWorkspace openURL:link.URL];
        }
    } else if ([action isEqualToString:@"openSpeechSettings"]) {
        NSURL *settings = [NSURL URLWithString:@"x-apple.systempreferences:com.apple.Accessibility-Settings.extension"];
        [NSWorkspace.sharedWorkspace openURL:settings];
    } else if ([action isEqualToString:@"showMainWindow"]) {
        [self showMainWindow:nil];
    }
}

- (void)windowDidExitFullScreen:(NSNotification *)notification {
    if (!self.pinAfterFullScreen) return;
    self.pinAfterFullScreen = NO;
    [self showDesktopCard];
}

- (void)windowDidFailToExitFullScreen:(NSWindow *)window {
    self.pinAfterFullScreen = NO;
}

- (void)createDesktopCard {
    NSRect visible = (self.window.screen ?: NSScreen.mainScreen).visibleFrame;
    NSRect frame = NSMakeRect(NSMaxX(visible) - kDesktopCardSize - 18, NSMinY(visible) + 18,
                              kDesktopCardSize, kDesktopCardSize);
    self.cardPanel = [[DesktopCardPanel alloc] initWithContentRect:frame
        styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
        backing:NSBackingStoreBuffered defer:NO];
    self.cardPanel.title = @"VoiceReader 桌面卡片";
    self.cardPanel.opaque = NO;
    self.cardPanel.backgroundColor = NSColor.clearColor;
    self.cardPanel.hasShadow = YES;
    self.cardPanel.hidesOnDeactivate = NO;
    self.cardPanel.level = NSFloatingWindowLevel;
    self.cardPanel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces |
                                         NSWindowCollectionBehaviorFullScreenAuxiliary;

    NSView *surface = [[NSView alloc] initWithFrame:self.cardPanel.contentView.bounds];
    surface.wantsLayer = YES;
    surface.layer.cornerRadius = kDesktopCardRadius;
    surface.layer.cornerCurve = kCACornerCurveContinuous;
    surface.layer.masksToBounds = YES;

    NSVisualEffectView *glass = [[NSVisualEffectView alloc] initWithFrame:surface.bounds];
    glass.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    glass.material = NSVisualEffectMaterialHUDWindow;
    glass.blendingMode = NSVisualEffectBlendingModeBehindWindow;
    glass.state = NSVisualEffectStateActive;
    [surface addSubview:glass];
    self.cardPanel.contentView = surface;
    NSString *savedOrigin = [NSUserDefaults.standardUserDefaults stringForKey:kCardOrigin];
    if (!savedOrigin) return;
    NSRect current = frame;
    current.origin = NSPointFromString(savedOrigin);
    for (NSScreen *screen in NSScreen.screens) {
        if (NSContainsRect(screen.visibleFrame, current)) {
            [self.cardPanel setFrameOrigin:current.origin];
            break;
        }
    }
}

- (void)showDesktopCard {
    if (!self.cardPanel) [self createDesktopCard];
    [self switchWindowMode:YES];
}

- (NSRect)screenContentRect:(NSWindow *)window {
    NSView *view = window.contentView;
    return [window convertRectToScreen:[view convertRect:view.bounds toView:nil]];
}

- (void)presentWindowMode:(BOOL)compact withSnapshot:(NSImage *)snapshot {
    NSWindow *source = compact ? self.window : self.cardPanel;
    NSWindow *target = compact ? self.cardPanel : self.window;
    NSPanel *overlay = nil;
    NSRect destination = [self screenContentRect:target];

    if (snapshot && source.isVisible) {
        overlay = [[NSPanel alloc] initWithContentRect:[self screenContentRect:source]
            styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
            backing:NSBackingStoreBuffered defer:NO];
        overlay.opaque = NO;
        overlay.backgroundColor = NSColor.clearColor;
        overlay.ignoresMouseEvents = YES;
        overlay.hasShadow = NO;
        overlay.level = NSFloatingWindowLevel + 1;
        overlay.collectionBehavior = NSWindowCollectionBehaviorTransient |
                                     NSWindowCollectionBehaviorIgnoresCycle;
        NSImageView *imageView = [[NSImageView alloc] initWithFrame:overlay.contentView.bounds];
        imageView.image = snapshot;
        imageView.imageScaling = NSImageScaleProportionallyUpOrDown;
        imageView.wantsLayer = YES;
        imageView.layer.cornerRadius = compact ? 13 : kDesktopCardRadius;
        imageView.layer.masksToBounds = YES;
        overlay.contentView = imageView;
        [overlay orderFrontRegardless];
    }

    if (!compact) [target deminiaturize:nil];
    BOOL animate = self.switchingWindows && !NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion;
    if (animate) target.alphaValue = 0;
    [self setCompactMode:compact];
    [source orderOut:nil];
    [target makeKeyAndOrderFront:nil];
    if (compact) [target invalidateShadow];
    else [NSApp activateIgnoringOtherApps:YES];

    if (!animate) {
        [overlay orderOut:nil];
        self.switchingWindows = NO;
        return;
    }
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *context) {
        context.duration = overlay ? 0.25 : 0.16;
        context.timingFunction = [CAMediaTimingFunction functionWithControlPoints:0.22 :1 :0.36 :1];
        [overlay.animator setFrame:destination display:YES];
        overlay.animator.alphaValue = 0;
        target.animator.alphaValue = 1;
    } completionHandler:^{
        [overlay orderOut:nil];
        target.alphaValue = 1;
        self.switchingWindows = NO;
    }];
}

- (void)switchWindowMode:(BOOL)compact {
    if (self.switchingWindows) return;
    NSWindow *source = compact ? self.window : self.cardPanel;
    NSWindow *target = compact ? self.cardPanel : self.window;
    BOOL canAnimate = source && source.isVisible && !source.isMiniaturized &&
        source != target && self.webView.window == source &&
        NSIntersectsRect(source.screen.frame, target.frame) &&
        !NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion;
    if (!canAnimate) {
        [self presentWindowMode:compact withSnapshot:nil];
        return;
    }

    self.switchingWindows = YES;
    __block BOOL waitingForSnapshot = YES;
    void (^present)(NSImage *) = ^(NSImage *snapshot) {
        if (!waitingForSnapshot) return;
        waitingForSnapshot = NO;
        [self presentWindowMode:compact withSnapshot:snapshot];
    };
    [self.webView takeSnapshotWithConfiguration:nil completionHandler:^(NSImage *image, NSError *error) {
        present(error ? nil : image);
    }];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 120 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{
        present(nil);
    });
}

- (void)setCompactMode:(BOOL)compact {
    NSView *content = compact ? self.cardPanel.contentView : self.window.contentView;
    if (self.webView.superview == content) return;
    [self.webView removeFromSuperview];
    self.webView.frame = content.bounds;
    [content addSubview:self.webView];
    NSString *script = compact ? @"setDesktopCardMode(true)" : @"setDesktopCardMode(false)";
    [self.webView evaluateJavaScript:script completionHandler:nil];
}

- (void)showMainWindow:(id)sender {
    [self switchWindowMode:NO];
}

- (void)menuPlay:(id)sender { postEndpoint(@"/api/hotkey/play"); }
- (void)menuPause:(id)sender { postEndpoint(@"/api/hotkey/toggle_pause"); }
- (void)menuReplay:(id)sender { postEndpoint(@"/api/hotkey/replay"); }
- (void)menuClipboard:(id)sender { postEndpoint(@"/api/hotkey/clipboard"); }

@end

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        VoiceReaderDelegate *delegate = [[VoiceReaderDelegate alloc] init];
        app.delegate = delegate;
        [app run];
    }
    return 0;
}

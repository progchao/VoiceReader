#import <Carbon/Carbon.h>
#import <Cocoa/Cocoa.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <WebKit/WebKit.h>
#import <QuartzCore/QuartzCore.h>
#include <math.h>

static const CGFloat kDesktopCardWidth = 280;
static const CGFloat kDesktopCardHeight = 160;
static const CGFloat kDesktopCardRadius = 22;
static const CGFloat kPetDiameter = 60;
static const CGFloat kPetInset = 60;
static const CGFloat kPetHeight = 132;
static const CGFloat kPetOvershootRoom = 8;
static const CGFloat kPetRightControlsRoom = 32;
static const CGFloat kPetDockDistance = 12;
static const NSTimeInterval kPetRevealDuration = 1;
static NSString *const kServerBase = @"http://127.0.0.1:18765";
static const NSTimeInterval kBackendStartupTimeout = 12.0;

typedef NS_ENUM(NSUInteger, PetEdge) {
    PetEdgeRight,
    PetEdgeLeft,
    PetEdgeFloating,
};

static CGFloat fitCoordinate(CGFloat position, CGFloat minimum, CGFloat maximum) {
    return MAX(minimum, MIN(position, maximum));
}

static NSScreen *screenAtPoint(NSPoint point, NSScreen *fallback) {
    for (NSScreen *screen in NSScreen.screens) {
        if (NSPointInRect(point, screen.frame)) return screen;
    }
    return fallback ?: NSScreen.mainScreen;
}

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
                    [self constrainToVisibleScreen];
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

- (void)constrainToVisibleScreen {
    NSScreen *screen = screenAtPoint(NSEvent.mouseLocation, self.screen);
    if (!screen) return;
    NSRect bounds = screen.visibleFrame;
    NSRect frame = self.frame;
    NSPoint origin = NSMakePoint(
        fitCoordinate(NSMinX(frame), NSMinX(bounds), NSMaxX(bounds) - NSWidth(frame)),
        fitCoordinate(NSMinY(frame), NSMinY(bounds), NSMaxY(bounds) - NSHeight(frame)));
    [self setFrameOrigin:origin];
}
@end

@interface DesktopPetPanel : NSPanel
@property (nonatomic, copy) BOOL (^isCorePoint)(NSPoint point);
@property (nonatomic, copy) void (^onDrag)(NSPoint start, NSPoint point, NSPoint direction, BOOL finished);
@property (nonatomic, strong) NSEvent *pendingMouseDown;
@property (nonatomic) NSPoint startMouse;
@property (nonatomic) NSPoint lastMouse;
@property (nonatomic) NSPoint dragDirection;
@property (nonatomic) BOOL dragging;
@end

@implementation DesktopPetPanel
- (BOOL)canBecomeKeyWindow { return YES; }
- (BOOL)canBecomeMainWindow { return NO; }
- (NSRect)constrainFrameRect:(NSRect)frameRect toScreen:(NSScreen *)screen { return frameRect; }

- (void)sendEvent:(NSEvent *)event {
    if (event.type == NSEventTypeLeftMouseDown && self.isCorePoint) {
        NSPoint point = [self convertPointToScreen:event.locationInWindow];
        if (self.isCorePoint(point)) {
            [self makeKeyWindow];
            self.pendingMouseDown = event;
            self.startMouse = self.lastMouse = point;
            self.dragDirection = NSZeroPoint;
            self.dragging = NO;
            return;
        }
    }
    if (self.pendingMouseDown && event.type == NSEventTypeLeftMouseDragged) {
        NSPoint point = [self convertPointToScreen:event.locationInWindow];
        if (self.dragging || hypot(point.x - self.startMouse.x, point.y - self.startMouse.y) >= 4) {
            NSPoint direction = NSMakePoint(point.x - self.lastMouse.x, point.y - self.lastMouse.y);
            if (hypot(direction.x, direction.y) >= 1) self.dragDirection = direction;
            self.lastMouse = point;
            self.dragging = YES;
            self.onDrag(self.startMouse, point, self.dragDirection, NO);
        }
        return;
    }
    if (self.pendingMouseDown && event.type == NSEventTypeLeftMouseUp) {
        NSEvent *down = self.pendingMouseDown;
        self.pendingMouseDown = nil;
        if (self.dragging) {
            NSPoint point = [self convertPointToScreen:event.locationInWindow];
            self.dragging = NO;
            self.onDrag(self.startMouse, point, self.dragDirection, YES);
            return;
        }
        [super sendEvent:down];
    }
    [super sendEvent:event];
}
@end

@interface VoiceReaderWebView : WKWebView
@end

@implementation VoiceReaderWebView
- (BOOL)acceptsFirstMouse:(NSEvent *)event {
    return [self.window isKindOfClass:DesktopPetPanel.class] || [super acceptsFirstMouse:event];
}
@end

@interface VoiceReaderDelegate : NSObject <NSApplicationDelegate, NSWindowDelegate, WKScriptMessageHandler>
@property (nonatomic, strong) NSWindow *window;
@property (nonatomic, strong) WKWebView *webView;
@property (nonatomic, strong) DesktopCardPanel *cardPanel;
@property (nonatomic, strong) DesktopPetPanel *petPanel;
@property (nonatomic, strong) NSTimer *floatingPointerTimer;
@property (nonatomic, strong) NSPanel *readingPreviewPanel;
@property (nonatomic, strong) NSTextField *readingPreviewLabel;
@property (nonatomic, copy) NSString *readingPreviewText;
@property (nonatomic) NSPoint readingPreviewAnchor;
@property (nonatomic) BOOL floatingPointerInside;
@property (nonatomic) BOOL clipboardHasText;
@property (nonatomic) BOOL showedClipboardHover;
@property (nonatomic) NSInteger clipboardChangeCount;
@property (nonatomic) PetEdge petEdge;
@property (nonatomic) NSPoint petDragStartCenter;
@property (nonatomic) NSPoint petFloatingCenter;
@property (nonatomic) BOOL petOpensRight;
@property (nonatomic) BOOL petDragActive;
@property (nonatomic) BOOL petHovered;
@property (nonatomic) BOOL petControlsVisible;
@property (nonatomic) BOOL petTucked;
@property (nonatomic) BOOL petReadingNeedsAttention;
@property (nonatomic) NSTimeInterval petRevealUntil;
@property (nonatomic) BOOL pinAfterFullScreen;
@property (nonatomic) BOOL petAfterFullScreen;
@property (nonatomic) NSPoint pendingModeLocation;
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
    NSImage *image = [NSImage imageWithSystemSymbolName:@"waveform" accessibilityDescription:@"VoiceReader"];
    [image setTemplate:YES];
    self.statusItem.button.image = image;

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

- (void)checkBackendWithCompletion:(void (^)(BOOL ready))completion {
    NSURL *url = [NSURL URLWithString:[NSString stringWithFormat:@"%@/api/health", kServerBase]];
    NSMutableURLRequest *req = [NSMutableURLRequest requestWithURL:url];
    req.timeoutInterval = 0.6;
    [[[NSURLSession sharedSession] dataTaskWithRequest:req completionHandler:^(NSData *d, NSURLResponse *r, NSError *e) {
        BOOL ready = NO;
        if (!e && [(NSHTTPURLResponse *)r statusCode] == 200 && d.length > 0) {
            id payload = [NSJSONSerialization JSONObjectWithData:d options:0 error:NULL];
            ready = [payload isKindOfClass:NSDictionary.class] && [payload[@"app"] isEqual:@"VoiceReader"];
        }
        dispatch_async(dispatch_get_main_queue(), ^{ completion(ready); });
    }] resume];
}

- (BOOL)launchBackend {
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
    return YES;
}

- (void)showBackendError {
    [self.webView loadHTMLString:@"<!doctype html><meta charset=utf-8><p style='font:16px -apple-system;padding:24px'>无法连接 VoiceReader 服务。请退出后重新打开。若仍然失败，请检查端口 18765。</p>" baseURL:nil];
}

- (void)loadReaderPage {
    [self.webView loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:kServerBase]]];
}

- (void)waitForBackendUntil:(NSTimeInterval)deadline {
    [self checkBackendWithCompletion:^(BOOL ready) {
        if (ready) {
            [self loadReaderPage];
        } else if (self.backendTask.running && NSProcessInfo.processInfo.systemUptime < deadline) {
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.2 * NSEC_PER_SEC)),
                           dispatch_get_main_queue(), ^{ [self waitForBackendUntil:deadline]; });
        } else {
            [self showBackendError];
        }
    }];
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    signal(SIGTERM, SIG_IGN);
    self.terminationSignal = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, dispatch_get_main_queue());
    dispatch_source_set_event_handler(self.terminationSignal, ^{ [NSApp terminate:nil]; });
    dispatch_resume(self.terminationSignal);

    [self setupMainMenu];
    [self setupStatusBar];
    [self registerGlobalHotkeys];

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
    self.webView = [[VoiceReaderWebView alloc] initWithFrame:webFrame configuration:cfg];
    self.webView.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    [self.webView setValue:@(NO) forKey:@"drawsBackground"];
    self.webView.underPageBackgroundColor = NSColor.clearColor;
    [self.window.contentView addSubview:self.webView];

    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];

    [self.webView loadHTMLString:@"<!doctype html><meta charset=utf-8><p style='font:16px -apple-system;padding:24px'>正在启动 VoiceReader…</p>" baseURL:nil];
    [self checkBackendWithCompletion:^(BOOL ready) {
        if (ready) {
            [self loadReaderPage];
        } else if ([self launchBackend]) {
            [self waitForBackendUntil:NSProcessInfo.processInfo.systemUptime + kBackendStartupTimeout];
        } else {
            [self showBackendError];
        }
    }];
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

- (NSPoint)modeLocationForValue:(id)value {
    if (![value isKindOfClass:NSDictionary.class]) return NSEvent.mouseLocation;
    NSNumber *x = value[@"x"];
    NSNumber *y = value[@"y"];
    if (![x isKindOfClass:NSNumber.class] || ![y isKindOfClass:NSNumber.class] ||
        !isfinite(x.doubleValue) || !isfinite(y.doubleValue)) return NSEvent.mouseLocation;
    NSRect bounds = self.webView.bounds;
    NSPoint point = NSMakePoint(NSMinX(bounds) + x.doubleValue,
        self.webView.isFlipped ? NSMinY(bounds) + y.doubleValue : NSMaxY(bounds) - y.doubleValue);
    return [self.window convertPointToScreen:[self.webView convertPoint:point toView:nil]];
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
    BOOL intoPet = [action isEqualToString:@"showDesktopPet"];
    if (intoPet || [action isEqualToString:@"showDesktopCard"]) {
        if (self.webView.window != self.window || self.switchingWindows) return;
        NSPoint location = [self modeLocationForValue:dict[@"value"]];
        if (self.window.styleMask & NSWindowStyleMaskFullScreen) {
            self.pinAfterFullScreen = YES;
            self.petAfterFullScreen = intoPet;
            self.pendingModeLocation = location;
            [self.window toggleFullScreen:nil];
        } else if (intoPet) {
            [self showDesktopPetAt:location];
        } else {
            [self showDesktopCardAt:location];
        }
    } else if ([action isEqualToString:@"restoreFromDesktopPet"] && self.webView.window == self.petPanel) {
        [self showMainWindow:nil];
    } else if ([action isEqualToString:@"desktopPetImport"] && self.webView.window == self.petPanel &&
               !self.petDragActive && !self.switchingWindows) {
        if ([self clipboardContainsText]) {
            [self.webView evaluateJavaScript:@"importClipboard().catch(() => {})" completionHandler:nil];
        }
    } else if ([action isEqualToString:@"floatingReadingPreview"] &&
               (self.webView.window == self.petPanel || self.webView.window == self.cardPanel) &&
               [dict[@"value"] isKindOfClass:NSDictionary.class]) {
        [self updateReadingPreview:dict[@"value"]];
    } else if ([action isEqualToString:@"desktopPetReadingStarted"] && self.webView.window == self.petPanel) {
        BOOL firstPlayback = [dict[@"value"] isEqual:@YES];
        if (firstPlayback && !self.petTucked && !self.petDragActive && !self.switchingWindows) {
            [self.webView evaluateJavaScript:@"playDesktopPetReadingBounce()" completionHandler:nil];
        }
        self.petRevealUntil = NSProcessInfo.processInfo.systemUptime + kPetRevealDuration;
        [self updateDesktopPet];
    } else if ([action isEqualToString:@"desktopPetRetryState"] && self.webView.window == self.petPanel) {
        self.petReadingNeedsAttention = [dict[@"value"] isEqual:@YES];
        self.petRevealUntil = NSProcessInfo.processInfo.systemUptime + kPetRevealDuration;
        [self updateDesktopPet];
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
    if (self.petAfterFullScreen) [self showDesktopPetAt:self.pendingModeLocation];
    else [self showDesktopCardAt:self.pendingModeLocation];
    self.petAfterFullScreen = NO;
}

- (void)windowDidFailToExitFullScreen:(NSWindow *)window {
    self.pinAfterFullScreen = NO;
    self.petAfterFullScreen = NO;
}

- (void)createDesktopCard {
    NSRect visible = (self.window.screen ?: NSScreen.mainScreen).visibleFrame;
    NSRect frame = NSMakeRect(NSMaxX(visible) - kDesktopCardWidth - 18, NSMinY(visible) + 18,
                              kDesktopCardWidth, kDesktopCardHeight);
    self.cardPanel = [[DesktopCardPanel alloc] initWithContentRect:frame
        styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
        backing:NSBackingStoreBuffered defer:NO];
    self.cardPanel.title = @"VoiceReader 朗读卡";
    self.cardPanel.opaque = NO;
    self.cardPanel.backgroundColor = NSColor.clearColor;
    self.cardPanel.hasShadow = YES;
    self.cardPanel.hidesOnDeactivate = NO;
    self.cardPanel.acceptsMouseMovedEvents = YES;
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
}

- (void)showDesktopCardAt:(NSPoint)location {
    if (!self.cardPanel) [self createDesktopCard];
    NSScreen *screen = screenAtPoint(location, self.window.screen);
    if (!screen) return;
    NSRect bounds = screen.visibleFrame;
    NSPoint origin = NSMakePoint(
        fitCoordinate(location.x - kDesktopCardWidth / 2, NSMinX(bounds), NSMaxX(bounds) - kDesktopCardWidth),
        fitCoordinate(location.y - kDesktopCardHeight / 2, NSMinY(bounds), NSMaxY(bounds) - kDesktopCardHeight));
    [self.cardPanel setFrameOrigin:origin];
    [self transitionToWindow:self.cardPanel];
}

- (NSRect)petPanelFrameIn:(NSRect)bounds at:(NSPoint)center {
    CGFloat width = kPetInset + kPetDiameter;
    if (self.petEdge != PetEdgeRight) width += kPetOvershootRoom;
    if (self.petEdge == PetEdgeFloating && self.petOpensRight) width += kPetRightControlsRoom;
    CGFloat x = center.x - kPetInset - kPetDiameter / 2;
    if (self.petEdge == PetEdgeLeft) x = NSMinX(bounds);
    if (self.petEdge == PetEdgeRight) x = NSMaxX(bounds) - width;
    CGFloat y = fitCoordinate(center.y - kPetHeight / 2,
                              NSMinY(bounds), NSMaxY(bounds) - kPetHeight);
    return NSMakeRect(x, y, width, kPetHeight);
}

- (NSRect)desktopPetCoreFrame {
    NSRect frame = self.petPanel.frame;
    CGFloat x = NSMinX(frame) + (self.petEdge == PetEdgeLeft ? 0 : kPetInset);
    CGFloat y = NSMidY(frame) - kPetDiameter / 2;
    if (self.petTucked) {
        CGFloat hidden = kPetDiameter * 2 / 3;
        x += self.petEdge == PetEdgeLeft ? -hidden : hidden;
    }
    return NSMakeRect(x, y, kPetDiameter, kPetDiameter);
}

- (void)updateDesktopPet {
    if (!self.petPanel.isVisible || self.petDragActive || self.switchingWindows) return;
    NSPoint mouse = NSEvent.mouseLocation;
    BOOL inPanel = NSMouseInRect(mouse, self.petPanel.frame, NO);
    BOOL onCore = [self isDesktopPetCorePoint:mouse];
    BOOL hovered = inPanel && (onCore || self.petControlsVisible);

    NSTimeInterval now = NSProcessInfo.processInfo.systemUptime;
    if (self.petHovered && !hovered) self.petRevealUntil = now + kPetRevealDuration;
    BOOL tucked = self.petEdge != PetEdgeFloating && !self.petReadingNeedsAttention &&
        !hovered && now >= self.petRevealUntil;
    BOOL controlsVisible = hovered || (self.petControlsVisible && now < self.petRevealUntil);
    self.petHovered = hovered;
    if (controlsVisible == self.petControlsVisible && tucked == self.petTucked) return;
    self.petControlsVisible = controlsVisible;
    self.petTucked = tucked;
    NSString *script = [NSString stringWithFormat:@"setDesktopPetAppearance(%@,%@)",
        tucked ? @"true" : @"false", controlsVisible ? @"true" : @"false"];
    [self.webView evaluateJavaScript:script completionHandler:nil];
}

- (NSString *)petPlacementArguments {
    NSString *edge = self.petEdge == PetEdgeLeft ? @"left" :
        self.petEdge == PetEdgeRight ? @"right" : @"floating";
    return [NSString stringWithFormat:@"'%@',%@", edge, self.petOpensRight ? @"true" : @"false"];
}

- (void)updateDesktopPetDirectionAt:(NSPoint)center inBounds:(NSRect)bounds {
    self.petOpensRight = self.petEdge == PetEdgeLeft ||
        (self.petEdge == PetEdgeFloating && center.x < NSMidX(bounds));
}

- (BOOL)isDesktopPetCorePoint:(NSPoint)point {
    NSRect core = [self desktopPetCoreFrame];
    return hypot(point.x - NSMidX(core), point.y - NSMidY(core)) <= kPetDiameter / 2;
}

- (void)moveDesktopPetFrom:(NSPoint)start to:(NSPoint)point direction:(NSPoint)direction finished:(BOOL)finished {
    if (!self.petDragActive) {
        NSRect core = [self desktopPetCoreFrame];
        self.petDragStartCenter = NSMakePoint(NSMidX(core), NSMidY(core));
        self.petDragActive = YES;
        self.floatingPointerInside = self.showedClipboardHover = NO;
        [self updateReadingPreview:@{}];
        self.petTucked = self.petHovered = self.petControlsVisible = NO;
        [self.webView evaluateJavaScript:@"setDesktopPetDragging()" completionHandler:nil];
    }

    NSScreen *screen = screenAtPoint(point, self.petPanel.screen);
    if (!screen) return;
    NSRect bounds = screen.visibleFrame;
    CGFloat radius = kPetDiameter / 2;
    NSPoint center = NSMakePoint(
        fitCoordinate(self.petDragStartCenter.x + point.x - start.x, NSMinX(bounds) + radius, NSMaxX(bounds) - radius),
        fitCoordinate(self.petDragStartCenter.y + point.y - start.y,
                      NSMinY(bounds) + kPetHeight / 2, NSMaxY(bounds) - kPetHeight / 2));
    CGFloat leftGap = center.x - radius - NSMinX(bounds);
    CGFloat rightGap = NSMaxX(bounds) - center.x - radius;
    self.petEdge = PetEdgeFloating;
    self.petOpensRight = NO;
    if (finished) {
        if (MIN(leftGap, rightGap) <= kPetDockDistance) {
            self.petEdge = leftGap < rightGap ? PetEdgeLeft : PetEdgeRight;
            center.x = self.petEdge == PetEdgeLeft ? NSMinX(bounds) + radius : NSMaxX(bounds) - radius;
        } else {
            CGFloat bottomGap = center.y - kPetHeight / 2 - NSMinY(bounds);
            CGFloat topGap = NSMaxY(bounds) - center.y - kPetHeight / 2;
            if (MIN(bottomGap, topGap) <= kPetDockDistance) {
                center.y = bottomGap < topGap ? NSMinY(bounds) + kPetHeight / 2 : NSMaxY(bounds) - kPetHeight / 2;
                direction = NSZeroPoint;
            }
        }
        self.petFloatingCenter = center;
        [self updateDesktopPetDirectionAt:center inBounds:bounds];
    }
    [self.petPanel setFrame:[self petPanelFrameIn:bounds at:center] display:YES];
    if (!finished) return;

    CGFloat length = hypot(direction.x, direction.y);
    CGFloat distance = self.petEdge == PetEdgeFloating ? MIN(7, length * .7) : 0;
    CGFloat dx = length ? direction.x / length * distance : 0;
    CGFloat dy = length ? -direction.y / length * distance : 0;
    self.petDragActive = NO;
    self.petRevealUntil = NSProcessInfo.processInfo.systemUptime + kPetRevealDuration;
    NSString *script = [NSString stringWithFormat:@"finishDesktopPetDrag(%@,%.3f,%.3f)", [self petPlacementArguments], dx, dy];
    [self.webView evaluateJavaScript:script completionHandler:nil];
    [self updateDesktopPet];
}

- (void)showDesktopPetAt:(NSPoint)location {
    if (self.switchingWindows || !self.window.isVisible || self.webView.window != self.window) return;
    NSScreen *screen = screenAtPoint(location, self.window.screen);
    if (!screen) return;
    NSRect bounds = screen.visibleFrame;
    CGFloat radius = kPetDiameter / 2;
    self.petEdge = PetEdgeFloating;
    self.petFloatingCenter = NSMakePoint(
        fitCoordinate(location.x, NSMinX(bounds) + radius, NSMaxX(bounds) - radius),
        fitCoordinate(location.y, NSMinY(bounds) + kPetHeight / 2, NSMaxY(bounds) - kPetHeight / 2));
    [self updateDesktopPetDirectionAt:self.petFloatingCenter inBounds:bounds];
    NSRect frame = [self petPanelFrameIn:bounds at:self.petFloatingCenter];
    if (!self.petPanel) {
        self.petPanel = [[DesktopPetPanel alloc] initWithContentRect:frame
            styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
            backing:NSBackingStoreBuffered defer:NO];
        self.petPanel.title = @"VoiceReader 朗读球";
        self.petPanel.opaque = NO;
        self.petPanel.backgroundColor = NSColor.clearColor;
        self.petPanel.hasShadow = NO;
        self.petPanel.hidesOnDeactivate = NO;
        self.petPanel.acceptsMouseMovedEvents = YES;
        self.petPanel.level = NSFloatingWindowLevel;
        self.petPanel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces |
                                            NSWindowCollectionBehaviorFullScreenAuxiliary;
        __weak VoiceReaderDelegate *weakSelf = self;
        self.petPanel.isCorePoint = ^BOOL(NSPoint point) {
            return [weakSelf isDesktopPetCorePoint:point];
        };
        self.petPanel.onDrag = ^(NSPoint start, NSPoint point, NSPoint direction, BOOL finished) {
            [weakSelf moveDesktopPetFrom:start to:point direction:direction finished:finished];
        };
    }
    [self.petPanel setFrame:frame display:NO];
    self.petTucked = NO;
    self.petReadingNeedsAttention = NO;
    self.petHovered = NO;
    self.petControlsVisible = NO;
    self.petRevealUntil = NSProcessInfo.processInfo.systemUptime + kPetRevealDuration;
    [self transitionToWindow:self.petPanel];
}

- (BOOL)clipboardContainsText {
    NSPasteboard *clipboard = NSPasteboard.generalPasteboard;
    if (self.clipboardChangeCount != clipboard.changeCount) {
        self.clipboardChangeCount = clipboard.changeCount;
        NSString *text = [clipboard stringForType:NSPasteboardTypeString];
        self.clipboardHasText = [text stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet].length > 0;
    }
    return self.clipboardHasText;
}

- (void)updateFloatingPointer {
    NSPoint mouse = NSEvent.mouseLocation;
    NSWindow *window = self.webView.window;
    BOOL pet = window == self.petPanel;
    BOOL inside = window.isVisible && !self.switchingWindows &&
        (pet ? (!self.petDragActive && [self isDesktopPetCorePoint:mouse] && NSPointInRect(mouse, window.frame))
             : (!self.cardPanel.dragging && NSPointInRect(mouse, window.frame)));
    BOOL clipboardText = inside && pet && [self clipboardContainsText];
    if (inside != self.floatingPointerInside || clipboardText != self.showedClipboardHover) {
        if (inside && !self.floatingPointerInside) self.readingPreviewAnchor = mouse;
        self.floatingPointerInside = inside;
        self.showedClipboardHover = clipboardText;
        if (!inside) [self updateReadingPreview:@{}];
        NSString *script = [NSString stringWithFormat:@"setFloatingPointer(%@,%@)",
            inside ? @"true" : @"false", clipboardText ? @"true" : @"false"];
        [self.webView evaluateJavaScript:script completionHandler:nil];
    }
    if (pet) [self updateDesktopPet];
}

- (void)startFloatingPointerTracking {
    self.clipboardChangeCount = -1;
    __weak VoiceReaderDelegate *weakSelf = self;
    self.floatingPointerTimer = [NSTimer timerWithTimeInterval:0.05 repeats:YES block:^(NSTimer *timer) {
        [weakSelf updateFloatingPointer];
    }];
    [NSRunLoop.mainRunLoop addTimer:self.floatingPointerTimer forMode:NSRunLoopCommonModes];
    [self updateFloatingPointer];
}

- (void)updateReadingPreview:(NSDictionary *)value {
    NSString *text = self.floatingPointerInside && !self.switchingWindows &&
        [value[@"text"] isKindOfClass:NSString.class] ? value[@"text"] : @"";
    if ([text isEqualToString:self.readingPreviewText ?: @""]) return;
    self.readingPreviewText = text;
    BOOL animate = !NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion;
    NSPanel *panel = self.readingPreviewPanel;
    if (!text.length) {
        if (!panel.isVisible) return;
        [NSAnimationContext runAnimationGroup:^(NSAnimationContext *context) {
            context.duration = animate ? .13 : 0;
            panel.animator.alphaValue = 0;
        } completionHandler:^{
            if (!self.readingPreviewText.length) [panel orderOut:nil];
        }];
        return;
    }

    if (!panel) {
        panel = [[NSPanel alloc] initWithContentRect:NSMakeRect(0, 0, 1, 1)
            styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
            backing:NSBackingStoreBuffered defer:NO];
        panel.opaque = NO;
        panel.backgroundColor = NSColor.clearColor;
        panel.hasShadow = YES;
        panel.ignoresMouseEvents = YES;
        panel.hidesOnDeactivate = NO;
        panel.level = NSFloatingWindowLevel + 1;
        panel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces |
                                   NSWindowCollectionBehaviorFullScreenAuxiliary;
        panel.contentView.wantsLayer = YES;
        panel.contentView.layer.cornerRadius = 10;
        panel.contentView.layer.masksToBounds = YES;
        self.readingPreviewPanel = panel;
    }

    NSScanner *scanner = [NSScanner scannerWithString:
        [value[@"color"] isKindOfClass:NSString.class] ? value[@"color"] : @""];
    unsigned int rgb = 0x51465f;
    if ([scanner scanString:@"#" intoString:nil]) [scanner scanHexInt:&rgb];
    panel.contentView.layer.backgroundColor = [NSColor colorWithSRGBRed:((rgb >> 16) & 255) / 255.0
        green:((rgb >> 8) & 255) / 255.0 blue:(rgb & 255) / 255.0 alpha:.97].CGColor;
    NSRect screen = screenAtPoint(self.readingPreviewAnchor, self.webView.window.screen).visibleFrame;
    NSFont *font = [NSFont systemFontOfSize:13];
    NSMutableParagraphStyle *paragraph = [[NSMutableParagraphStyle alloc] init];
    paragraph.minimumLineHeight = 20;
    paragraph.maximumLineHeight = 20;
    NSAttributedString *content = [[NSAttributedString alloc] initWithString:text
        attributes:@{NSFontAttributeName: font, NSParagraphStyleAttributeName: paragraph,
                     NSForegroundColorAttributeName: [NSColor colorWithWhite:.97 alpha:1]}];
    CGFloat width = MIN(480, NSWidth(screen) - 28);
    NSRect measured = [content boundingRectWithSize:NSMakeSize(width, CGFLOAT_MAX)
        options:NSStringDrawingUsesLineFragmentOrigin | NSStringDrawingUsesFontLeading];
    NSSize size = NSMakeSize(MIN(width, ceil(NSWidth(measured))) + 20,
                             MIN(NSHeight(screen), ceil(NSHeight(measured)) + 16));
    NSPoint cursor = self.readingPreviewAnchor;
    NSRect frame = NSMakeRect(
        fitCoordinate(cursor.x + 30, NSMinX(screen), NSMaxX(screen) - size.width),
        fitCoordinate(cursor.y - 30 - size.height, NSMinY(screen), NSMaxY(screen) - size.height),
        size.width, size.height);

    NSTextField *previous = self.readingPreviewLabel;
    BOOL opening = !panel.isVisible || panel.alphaValue < .05;
    if (opening && animate) {
        NSRect initial = NSOffsetRect(frame, -9, 9);
        [panel setFrame:initial display:NO];
        panel.alphaValue = 0;
    } else if (opening) {
        [panel setFrame:frame display:NO];
    }
    NSTextField *label = [NSTextField wrappingLabelWithString:@""];
    label.attributedStringValue = content;
    label.frame = NSInsetRect(NSMakeRect(0, 0, size.width, size.height), 8, 7);
    label.autoresizingMask = NSViewMinYMargin;
    label.alphaValue = animate ? 0 : 1;
    [panel.contentView addSubview:label];
    self.readingPreviewLabel = label;
    if (opening) [panel orderFrontRegardless];
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *context) {
        context.duration = animate ? .20 : 0;
        context.timingFunction = [CAMediaTimingFunction functionWithControlPoints:.22 :1 :.36 :1];
        [panel.animator setFrame:frame display:YES];
        panel.animator.alphaValue = 1;
        previous.animator.alphaValue = 0;
        label.animator.alphaValue = 1;
    } completionHandler:^{
        [previous removeFromSuperview];
    }];
}

- (void)applicationDidChangeScreenParameters:(NSNotification *)notification {
    if (!self.petPanel.isVisible) return;
    NSPoint center = self.petFloatingCenter;
    NSScreen *screen = screenAtPoint(center, self.petPanel.screen);
    if (!screen) return;
    NSRect bounds = screen.visibleFrame;
    CGFloat radius = kPetDiameter / 2;
    center.x = fitCoordinate(center.x, NSMinX(bounds) + radius, NSMaxX(bounds) - radius);
    self.petFloatingCenter = center;
    [self updateDesktopPetDirectionAt:center inBounds:bounds];
    [self.petPanel setFrame:[self petPanelFrameIn:bounds at:center] display:YES];
    NSString *script = [NSString stringWithFormat:@"setDesktopPetPlacement(%@)", [self petPlacementArguments]];
    [self.webView evaluateJavaScript:script completionHandler:nil];
}

- (void)hideDesktopPet {
    [self.petPanel orderOut:nil];
}

- (NSRect)screenContentRect:(NSWindow *)window {
    NSView *view = window.contentView;
    return [window convertRectToScreen:[view convertRect:view.bounds toView:nil]];
}

- (NSRect)transitionRectForWindow:(NSWindow *)window {
    NSRect content = [self screenContentRect:window];
    return window == self.petPanel ? NSIntersectionRect(content, [self desktopPetCoreFrame]) : content;
}

- (void)presentWindow:(NSWindow *)target fromWindow:(NSWindow *)source
           sourceRect:(NSRect)sourceRect snapshot:(NSImage *)snapshot animate:(BOOL)animate {
    BOOL main = target == self.window;
    BOOL pet = target == self.petPanel;
    NSRect destination = [self transitionRectForWindow:target];
    NSPanel *overlay = nil;
    if (snapshot) {
        overlay = [[NSPanel alloc] initWithContentRect:sourceRect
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
        imageView.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
        imageView.image = snapshot;
        imageView.imageScaling = NSImageScaleAxesIndependently;
        imageView.wantsLayer = YES;
        imageView.layer.cornerRadius = source == self.petPanel ? NSHeight(sourceRect) / 2 :
            source == self.cardPanel ? kDesktopCardRadius : 13;
        imageView.layer.masksToBounds = YES;
        overlay.contentView = imageView;
        [overlay orderFrontRegardless];
    }

    if (main) [target deminiaturize:nil];
    target.alphaValue = animate ? 0 : 1;
    [self attachWebViewTo:target.contentView];
    NSString *script = pet ? [NSString stringWithFormat:@"setDesktopPetMode(%@,%.0f)", [self petPlacementArguments],
        MAX(.18, NSEvent.doubleClickInterval) * 1000] :
        main ? @"setDesktopCardMode(false)" : @"setDesktopCardMode(true)";
    [self.webView evaluateJavaScript:script completionHandler:nil];
    if (source == self.petPanel) [self hideDesktopPet];
    else [source orderOut:nil];
    if (pet) [target orderFrontRegardless];
    else [target makeKeyAndOrderFront:nil];
    if (main) [NSApp activateIgnoringOtherApps:YES];
    else if (!pet) [target invalidateShadow];

    void (^finish)(void) = ^{
        [overlay orderOut:nil];
        target.alphaValue = 1;
        self.switchingWindows = NO;
        if (!main) [self startFloatingPointerTracking];
    };
    if (!animate) {
        finish();
        return;
    }
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *context) {
        context.duration = overlay ? (main ? 0.42 : 0.38) : 0.28;
        context.timingFunction = [CAMediaTimingFunction functionWithControlPoints:0.22 :1 :0.36 :1];
        if (overlay) {
            CALayer *layer = overlay.contentView.layer;
            CABasicAnimation *corners = [CABasicAnimation animationWithKeyPath:@"cornerRadius"];
            corners.fromValue = @(layer.cornerRadius);
            layer.cornerRadius = pet ? kPetDiameter / 2 : main ? 13 : kDesktopCardRadius;
            corners.toValue = @(layer.cornerRadius);
            corners.duration = context.duration;
            corners.timingFunction = context.timingFunction;
            [layer addAnimation:corners forKey:@"windowTransitionCorners"];
        }
        [overlay.animator setFrame:destination display:YES];
        overlay.animator.alphaValue = 0;
        target.animator.alphaValue = 1;
    } completionHandler:finish];
}

- (void)transitionToWindow:(NSWindow *)target {
    if (self.switchingWindows) return;
    NSWindow *source = self.webView.window;
    if (source == target) {
        [target deminiaturize:nil];
        [target makeKeyAndOrderFront:nil];
        [NSApp activateIgnoringOtherApps:YES];
        return;
    }

    BOOL animate = source.isVisible && !source.isMiniaturized &&
        !NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion;
    NSRect sourceRect = animate ? [self transitionRectForWindow:source] : NSZeroRect;
    self.switchingWindows = YES;
    [self.floatingPointerTimer invalidate];
    self.floatingPointerTimer = nil;
    self.floatingPointerInside = NO;
    self.showedClipboardHover = NO;
    [self updateReadingPreview:@{}];
    if (!animate || NSIsEmptyRect(sourceRect)) {
        [self presentWindow:target fromWindow:source sourceRect:sourceRect snapshot:nil animate:NO];
        return;
    }

    __block BOOL waitingForSnapshot = YES;
    void (^present)(NSImage *) = ^(NSImage *snapshot) {
        if (!waitingForSnapshot) return;
        waitingForSnapshot = NO;
        [self presentWindow:target fromWindow:source sourceRect:sourceRect snapshot:snapshot animate:YES];
    };
    WKSnapshotConfiguration *configuration = [[WKSnapshotConfiguration alloc] init];
    configuration.rect = [self.webView convertRect:[source convertRectFromScreen:sourceRect] fromView:nil];
    [self.webView takeSnapshotWithConfiguration:configuration completionHandler:^(NSImage *image, NSError *error) {
        present(error ? nil : image);
    }];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 120 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{
        present(nil);
    });
}

- (void)attachWebViewTo:(NSView *)content {
    if (self.webView.superview == content) return;
    [self.webView removeFromSuperview];
    self.webView.frame = content.bounds;
    [content addSubview:self.webView];
}

- (void)showMainWindow:(id)sender {
    if (self.switchingWindows) return;
    NSWindow *source = self.webView.window;
    if (source && source != self.window) {
        NSRect anchor = [self transitionRectForWindow:source];
        if (NSIsEmptyRect(anchor)) anchor = source.frame;
        NSPoint center = NSMakePoint(NSMidX(anchor), NSMidY(anchor));
        NSScreen *screen = screenAtPoint(center, source.screen);
        if (screen) {
            NSRect bounds = screen.visibleFrame;
            NSRect frame = self.window.frame;
            frame.size.width = MIN(NSWidth(frame), NSWidth(bounds));
            frame.size.height = MIN(NSHeight(frame), NSHeight(bounds));
            frame.origin = NSMakePoint(NSMidX(bounds) - NSWidth(frame) / 2, NSMidY(bounds) - NSHeight(frame) / 2);
            [self.window setFrame:frame display:NO];
        }
    }
    [self transitionToWindow:self.window];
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

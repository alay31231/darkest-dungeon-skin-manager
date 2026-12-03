// Build with scripts/build_desktop_window.zsh.
#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>

@interface DesktopWindow : NSObject <NSApplicationDelegate, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate>
@property (strong) NSWindow *window;
@property (strong) WKWebView *web;
@property (strong) NSTask *service;
@property (strong) NSURL *address;
@property BOOL closing;
@property BOOL english;
@end

@implementation DesktopWindow
- (void)notice:(NSString *)text {
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = text;
    [alert addButtonWithTitle:self.english ? @"OK" : @"好"];
    [alert runModal];
}

- (void)applicationDidFinishLaunching:(NSNotification *)note {
    NSMenu *menu = [[NSMenu alloc] init];
    NSMenuItem *appItem = [menu addItemWithTitle:@"" action:nil keyEquivalent:@""];
    appItem.submenu = [[NSMenu alloc] init];
    [appItem.submenu addItemWithTitle:@"退出地牢工坊" action:@selector(terminate:) keyEquivalent:@"q"];
    NSMenuItem *edit = [menu addItemWithTitle:@"编辑" action:nil keyEquivalent:@""];
    edit.submenu = [[NSMenu alloc] initWithTitle:@"编辑"];
    for (NSArray *item in @[@[@"剪切", @"cut:", @"x"], @[@"复制", @"copy:", @"c"],
                            @[@"粘贴", @"paste:", @"v"], @[@"全选", @"selectAll:", @"a"]]) {
        [edit.submenu addItemWithTitle:item[0] action:NSSelectorFromString(item[1]) keyEquivalent:item[2]];
    }
    NSApp.mainMenu = menu;
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,1160,760)
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
        backing:NSBackingStoreBuffered defer:NO];
    self.window.delegate = self;
    self.window.releasedWhenClosed = NO;
    self.window.title = @"暗黑地牢 · Mod 整合器";
    self.window.contentMinSize = NSMakeSize(780,500);
    [self.window center];
    [self.window setFrameAutosaveName:@"DarkestDungeonManagerWindow"];
    WKWebViewConfiguration *configuration = [[WKWebViewConfiguration alloc] init];
    configuration.mediaTypesRequiringUserActionForPlayback = WKAudiovisualMediaTypeNone;
    self.web = [[WKWebView alloc] initWithFrame:NSZeroRect configuration:configuration];
    self.web.UIDelegate = self;
    self.web.navigationDelegate = self;
    self.window.contentView = self.web;
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    [self.web loadHTMLString:@"<body style='background:#161820;color:#ddd;font:16px system-ui;padding:40px'>正在打开本地资料库…</body>" baseURL:nil];

    NSURL *root = NSBundle.mainBundle.bundleURL.URLByDeletingLastPathComponent;
    self.service = [[NSTask alloc] init];
    self.service.executableURL = [root URLByAppendingPathComponent:@"scripts/launch_web_gui.zsh"];
    self.service.arguments = @[@"--no-browser"];
    NSPipe *pipe = [NSPipe pipe];
    self.service.standardOutput = pipe;
    __weak DesktopWindow *owner = self;
    self.service.terminationHandler = ^(NSTask *task) {
        dispatch_async(dispatch_get_main_queue(), ^{
            DesktopWindow *self = owner;
            if (!self.closing && task.terminationStatus != 0)
                [self notice:@"本地服务已停止。请用管理器目录中的启动命令查看错误。"];
            self.closing = YES;
            [NSApp terminate:nil];
        });
    };
    NSError *error;
    if (![self.service launchAndReturnError:&error]) {
        [self notice:error.localizedDescription];
        self.closing = YES;
        [NSApp terminate:nil];
        return;
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
        // The service prints its private loopback URL as one flushed line.
        NSMutableData *line = [NSMutableData data];
        NSFileHandle *reader = pipe.fileHandleForReading;
        while (line.length < 2048) {
            NSData *byte = [reader readDataOfLength:1];
            if (!byte.length || *(const char *)byte.bytes == '\n') break;
            [line appendData:byte];
        }
        NSString *message = [[NSString alloc] initWithData:line encoding:NSUTF8StringEncoding];
        NSString *prefix = @"暗黑地牢 Mod 整合器：";
        NSURL *url = [message hasPrefix:prefix] ? [NSURL URLWithString:[message substringFromIndex:prefix.length]] : nil;
        dispatch_async(dispatch_get_main_queue(), ^{
            if (self.closing || !self.service.running) return;
            if (![url.host isEqualToString:@"127.0.0.1"] || ![url.scheme isEqualToString:@"http"] || !url.port) {
                [self notice:@"本地服务没有返回有效的启动地址。"];
                [self.service terminate];
                return;
            }
            self.address = url;
            [self.web loadRequest:[NSURLRequest requestWithURL:url]];
        });
        [reader readDataToEndOfFile];
    });
}

- (void)webView:(WKWebView *)web didFinishNavigation:(WKNavigation *)navigation {
    if (!self.address || ![web.URL.host isEqualToString:self.address.host]) return;
    [web evaluateJavaScript:@"document.documentElement.lang" completionHandler:^(id value, NSError *error) {
        if (error || ![value isKindOfClass:NSString.class]) return;
        self.english = [value isEqualToString:@"en"];
        self.window.title = self.english ? @"Darkest Dungeon · Mod Manager" : @"暗黑地牢 · Mod 整合器";
        NSMenuItem *appItem = [NSApp.mainMenu itemAtIndex:0];
        [appItem.submenu itemAtIndex:0].title = self.english ? @"Quit Dungeon Workshop" : @"退出地牢工坊";
        NSMenuItem *edit = [NSApp.mainMenu itemAtIndex:1];
        edit.title = self.english ? @"Edit" : @"编辑";
        NSArray *labels = self.english ? @[@"Cut", @"Copy", @"Paste", @"Select All"] : @[@"剪切", @"复制", @"粘贴", @"全选"];
        for (NSInteger i = 0; i < (NSInteger)labels.count; i++) [edit.submenu itemAtIndex:i].title = labels[i];
    }];
}

- (void)webView:(WKWebView *)web decidePolicyForNavigationAction:(WKNavigationAction *)action decisionHandler:(void (^)(WKNavigationActionPolicy))reply {
    NSURL *url = action.request.URL;
    if (action.navigationType == WKNavigationTypeLinkActivated &&
        [url.absoluteString isEqualToString:@"https://github.com/alay31231/darkest-dungeon-skin-manager"]) {
        [NSWorkspace.sharedWorkspace openURL:url];
        reply(WKNavigationActionPolicyCancel);
        return;
    }
    BOOL local = [url.scheme isEqual:self.address.scheme] && [url.host isEqual:self.address.host] && [url.port isEqual:self.address.port];
    reply(local || [url.absoluteString isEqualToString:@"about:blank"] ? WKNavigationActionPolicyAllow : WKNavigationActionPolicyCancel);
}

- (void)webView:(WKWebView *)web runJavaScriptConfirmPanelWithMessage:(NSString *)text initiatedByFrame:(WKFrameInfo *)frame completionHandler:(void (^)(BOOL))reply {
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = text;
    [alert addButtonWithTitle:self.english ? @"Confirm" : @"确认"];
    [alert addButtonWithTitle:self.english ? @"Cancel" : @"取消"];
    reply([alert runModal] == NSAlertFirstButtonReturn);
}
- (void)webView:(WKWebView *)web runJavaScriptTextInputPanelWithPrompt:(NSString *)prompt defaultText:(NSString *)value initiatedByFrame:(WKFrameInfo *)frame completionHandler:(void (^)(NSString *))reply {
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = prompt;
    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(0,0,320,24)];
    field.stringValue = value ?: @"";
    alert.accessoryView = field;
    alert.window.initialFirstResponder = field;
    [alert addButtonWithTitle:self.english ? @"Save" : @"保存"];
    [alert addButtonWithTitle:self.english ? @"Cancel" : @"取消"];
    reply([alert runModal] == NSAlertFirstButtonReturn ? field.stringValue : nil);
}
- (BOOL)windowShouldClose:(NSWindow *)window {
    [NSApp terminate:nil];
    return NO;
}

- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    if (self.closing || !self.service.running) return NSTerminateNow;
    if (!self.address) {
        self.closing = YES;
        [self.service terminate];
        return NSTerminateNow;
    }
    NSURLComponents *parts = [NSURLComponents componentsWithURL:self.address resolvingAgainstBaseURL:NO];
    NSURLQueryItem *token = [parts.queryItems filteredArrayUsingPredicate:[NSPredicate predicateWithFormat:@"name == 'token'"]].firstObject;
    parts.path = @"/api/quit";
    parts.query = nil;
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:parts.URL];
    request.HTTPMethod = @"POST";
    [request setValue:token.value forHTTPHeaderField:@"X-Skin-Manager-Token"];
    [[[NSURLSession sharedSession] dataTaskWithRequest:request completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
        dispatch_async(dispatch_get_main_queue(), ^{
            NSInteger status = [(NSHTTPURLResponse *)response statusCode];
            if (status == 200 || !self.service.running) {
                self.closing = YES;
                [NSApp replyToApplicationShouldTerminate:YES];
            } else {
                [NSApp replyToApplicationShouldTerminate:NO];
                [self.window makeKeyAndOrderFront:nil];
                [self notice:status == 409 ? @"当前操作仍在进行，请完成后退出。" : @"暂时无法关闭本地服务，请稍后重试。"];
            }
        });
    }] resume];
    return NSTerminateLater;
}
@end

int main(void) {
    @autoreleasepool {
        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        __attribute__((objc_precise_lifetime)) DesktopWindow *delegate = [[DesktopWindow alloc] init];
        app.delegate = delegate;
        [app run];
        (void)delegate.window;
    }
    return 0;
}

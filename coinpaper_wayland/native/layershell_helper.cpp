#include <QGuiApplication>
#include <QScreen>
#include <QString>
#include <QWindow>
#include <LayerShellQt/Window>

// Configure an existing Qt Quick window as a click-through background layer.
extern "C" int coinpaper_layer_shell_configure(
    void *window_ptr, void *screen_ptr, const char *scope)
{
    if (!window_ptr)
        return -1;
    QWindow *window = static_cast<QWindow *>(window_ptr);
    LayerShellQt::Window *layer = LayerShellQt::Window::get(window);
    if (!layer)
        return -2;
    layer->setLayer(LayerShellQt::Window::LayerBackground);
    layer->setAnchors(LayerShellQt::Window::Anchors(
        LayerShellQt::Window::AnchorTop
        | LayerShellQt::Window::AnchorBottom
        | LayerShellQt::Window::AnchorLeft
        | LayerShellQt::Window::AnchorRight));
    layer->setExclusiveZone(-1);
    layer->setKeyboardInteractivity(
        LayerShellQt::Window::KeyboardInteractivityNone);
    layer->setActivateOnShow(false);
    layer->setCloseOnDismissed(true);
    layer->setScope(QString::fromUtf8(scope ? scope : "coinpaper-wayland"));
    QScreen *screen = screen_ptr
        ? static_cast<QScreen *>(screen_ptr)
        : QGuiApplication::primaryScreen();
    if (screen)
        layer->setScreen(screen);
    // Qt Wayland sends an empty wl_surface input region for this flag.
    window->setFlag(Qt::WindowTransparentForInput, true);
    return 0;
}

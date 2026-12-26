import QtQuick

// Engine-owned host. Core Stage.qml stays unmodified and is loaded at runtime.
Item {
    id: host
    property url sceneSource
    property real logicalWidth: 480
    property real logicalHeight: 270
    property real outputScale: 1
    property string loadingText: "LOADING QUOTES..."
    property string noQuotesText: "NO QUOTES AVAILABLE"
    property string clockHint: "CHECK THE SYSTEM DATE AND TIME"
    property string dataState: "loading"
    readonly property bool dataPending: dataState !== "ready"
    readonly property bool clockSkew: dataState === "clock_skew"
    readonly property string dataMessage: dataState === "loading"
        ? loadingText : noQuotesText
    readonly property string dataText: dataMessage
        + (clockSkew ? "\n" + clockHint : "")
    readonly property int overlayTextSize: Math.max(
        11,
        Math.round(
            Math.min(logicalWidth, logicalHeight) * 0.024 * outputScale
        )
    )
    readonly property Item stageItem: loader.item
    width: Math.round(logicalWidth * outputScale)
    height: Math.round(logicalHeight * outputScale)

    Item {
        id: viewport
        width: host.logicalWidth
        height: host.logicalHeight
        scale: host.outputScale
        transformOrigin: Item.TopLeft

        Loader {
            id: loader
            objectName: "coreStageLoader"
            anchors.fill: parent
            visible: host.dataState === "ready"
            source: host.sceneSource
            onLoaded: {
                // Stage.qml has no fixed root size; keep its layout in logical pixels.
                item.width = Qt.binding(function() { return viewport.width })
                item.height = Qt.binding(function() { return viewport.height })
            }
            onStatusChanged: {
                if (status === Loader.Error)
                    console.error("Core Stage failed to load: " + source)
            }
        }
    }

    Rectangle {
        id: dataOverlay
        anchors.fill: parent
        z: 100
        visible: host.dataPending
        color: "#0b1115"

        Text {
            objectName: "dataOverlayText"
            anchors.centerIn: parent
            text: host.dataText
            horizontalAlignment: Text.AlignHCenter
            color: "#dae6ed"
            opacity: 0.72
            font.family: "Adwaita Sans"
            font.pixelSize: host.overlayTextSize
            font.letterSpacing: host.overlayTextSize * 0.08
        }
    }
}

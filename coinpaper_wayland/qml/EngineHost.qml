import QtQuick

// Engine-owned host. Core Stage.qml stays unmodified and is loaded at runtime.
Item {
    id: host
    property url sceneSource
    property real logicalWidth: 480
    property real logicalHeight: 270
    property real outputScale: 1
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
}

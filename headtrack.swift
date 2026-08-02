// headtrack.swift — stream AirPods head orientation to stdout as JSON lines.
//
// CoreMotion is not reachable from Python, so this is the bridge. It prints
// one line per sample; nova reads stdout and does the gesture detection.
//
//   swiftc -O -o headtrack headtrack.swift
//   ./headtrack                 # raw stream
//   ./headtrack --check         # just say whether it works and exit
//
// AirPods 4 support head tracking for spatial audio, so the sensors exist.
// Whether Apple exposes them through CMHeadphoneMotionManager for this model
// is undocumented — --check answers it definitively.
//
// macOS may ask for motion permission. If it exits immediately with
// "not available", make sure the AirPods are connected AND playing or
// recording audio: the sensors only wake when the audio route is active.

import CoreMotion
import Foundation

let args = CommandLine.arguments
let checkOnly = args.contains("--check")

let manager = CMHeadphoneMotionManager()

if !manager.isDeviceMotionAvailable {
    FileHandle.standardError.write(
        "not available — AirPods not connected, audio route inactive, or model unsupported\n"
            .data(using: .utf8)!)
    print("{\"available\":false}")
    exit(1)
}

if checkOnly {
    print("{\"available\":true}")
    exit(0)
}

var sampleCount = 0

manager.startDeviceMotionUpdates(to: OperationQueue.main) { motion, error in
    if let error = error {
        FileHandle.standardError.write("error: \(error.localizedDescription)\n"
            .data(using: .utf8)!)
        return
    }
    guard let m = motion else { return }
    let a = m.attitude
    sampleCount += 1

    // pitch = nodding, yaw = turning, roll = tilting. Radians.
    let line = String(
        format: "{\"t\":%.3f,\"pitch\":%.4f,\"yaw\":%.4f,\"roll\":%.4f,\"n\":%d}",
        Date().timeIntervalSince1970, a.pitch, a.yaw, a.roll, sampleCount)
    print(line)
    fflush(stdout)
}

// Exit cleanly when the AirPods disconnect rather than hanging forever.
signal(SIGINT) { _ in exit(0) }
signal(SIGTERM) { _ in exit(0) }

RunLoop.main.run()

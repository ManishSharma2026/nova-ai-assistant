// whereami.swift — one location fix from CoreLocation, as JSON, then exit.
//
//     swiftc -O whereami.swift -o whereami
//     ./whereami
//     {"lat":47.6205,"lon":-122.3493,"place":"Seattle, WA"}
//
// Why a separate binary rather than doing this in Python: CoreLocation needs
// a running CFRunLoop and a delegate callback. Bridging that through PyObjC
// means installing PyObjC and blocking the interpreter. A 40-line Swift
// binary that prints one line and exits is simpler and has no dependencies.
//
// First run triggers the macOS permission prompt for whatever launched it —
// usually Terminal. Deny it and this exits non-zero, and location.py falls
// back to IP lookup, which is the correct behaviour for a refused permission.

import CoreLocation
import Foundation

final class Once: NSObject, CLLocationManagerDelegate {
    private let manager = CLLocationManager()
    private var done = false

    func start() {
        manager.delegate = self
        // Best, not HundredMeters. The difference between "Tumwater" and
        // "Hilton Garden Inn, Tumwater" is whether the fix is tight enough
        // for the geocoder to match a specific building.
        manager.desiredAccuracy = kCLLocationAccuracyBest
        manager.requestWhenInUseAuthorization()
        manager.startUpdatingLocation()
    }

    func locationManager(_ m: CLLocationManager, didUpdateLocations locs: [CLLocation]) {
        guard !done, let loc = locs.last else { return }
        done = true
        m.stopUpdatingLocation()

        // Reverse geocode for a human-readable place. It needs the network,
        // so a failure here still emits coordinates rather than nothing —
        // the numbers are what callers actually need.
        CLGeocoder().reverseGeocodeLocation(loc) { marks, _ in
            var place = ""       // the useful, specific answer
            var city  = ""       // always present, as a floor

            if let p = marks?.first {
                city = [p.locality, p.administrativeArea]
                    .compactMap { $0 }.joined(separator: ", ")

                // Most specific first. areasOfInterest is where Apple puts
                // named venues — "Hilton Garden Inn", "Sea-Tac Airport" —
                // which is what you actually mean when you ask where you are
                // while sitting in one. Falling straight to locality answers
                // "Tumwater" when the honest answer is the building.
                if let poi = p.areasOfInterest?.first, !poi.isEmpty {
                    place = poi
                } else if let street = p.thoroughfare {
                    let num = p.subThoroughfare.map { $0 + " " } ?? ""
                    place = num + street
                } else if let sub = p.subLocality {
                    place = sub
                }

                if !place.isEmpty && !city.isEmpty {
                    place += ", " + city
                } else if place.isEmpty {
                    place = city
                }
            }

            let c = loc.coordinate
            // JSON-escape: a venue called O'Reilly's would otherwise break it.
            func esc(_ s: String) -> String {
                s.replacingOccurrences(of: "\\", with: "\\\\")
                 .replacingOccurrences(of: "\"", with: "\\\"")
            }
            print("""
            {"lat":\(c.latitude),"lon":\(c.longitude),\
            "place":"\(esc(place))","city":"\(esc(city))",\
            "accuracy":\(Int(loc.horizontalAccuracy))}
            """)
            exit(0)
        }
    }

    func locationManager(_ m: CLLocationManager, didFailWithError error: Error) {
        FileHandle.standardError.write("location failed: \(error.localizedDescription)\n".data(using: .utf8)!)
        exit(1)
    }

    func locationManagerDidChangeAuthorization(_ m: CLLocationManager) {
        // Report the real status rather than letting it time out silently.
        // "timed out" sends you looking for a slow GPS fix when the actual
        // problem is that nobody ever granted permission.
        switch m.authorizationStatus {
        case .denied:
            err("permission denied — System Settings > Privacy & Security > "
                + "Location Services, enable it for this app")
            exit(2)
        case .restricted:
            err("location is restricted on this Mac (parental controls or MDM)")
            exit(3)
        case .notDetermined:
            // Normal on first run: the prompt is being shown. If no prompt
            // appears at all, this binary is not in an app bundle — macOS
            // cannot attribute the request to anything and stays silent.
            break
        default:
            break
        }
    }
}

func err(_ s: String) {
    FileHandle.standardError.write((s + "\n").data(using: .utf8)!)
}

if !CLLocationManager.locationServicesEnabled() {
    err("Location Services is switched off for the whole Mac — "
        + "System Settings > Privacy & Security > Location Services")
    exit(4)
}

let once = Once()
once.start()

// Give up rather than hang forever — a wedged fix would block whatever asked.
DispatchQueue.main.asyncAfter(deadline: .now() + 12) {
    let status = CLLocationManager().authorizationStatus
    if status == .notDetermined {
        err("no permission prompt appeared. This binary is not inside an app "
            + "bundle, so macOS has nothing to attribute the request to. "
            + "Run ./build_whereami.sh to build the bundled version.")
        exit(5)
    }
    err("timed out waiting for a fix (status: \(status.rawValue))")
    exit(1)
}
RunLoop.main.run()

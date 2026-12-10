import SwiftUI

/// The one accent colour: warm lamp-glow amber (AccentColor in the asset catalogue).
enum Theme {
    static let accent = Color.accentColor
    static let cardRadius: CGFloat = 22
}

/// A rounded card on the system material, with a small symbol + caption header.
struct Card<Content: View>: View {
    var title: String
    var symbol: String
    var trailing: String? = nil
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 6) {
                Image(systemName: symbol).foregroundStyle(Theme.accent)
                Text(title.uppercased()).font(.caption.weight(.semibold)).foregroundStyle(.secondary).tracking(0.6)
                Spacer()
                if let trailing { Text(trailing).font(.caption).foregroundStyle(.secondary) }
            }
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)   // cards in a row share height, top-aligned
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
    }
}

/// A calm placeholder for data that isn't there yet (route not deployed, nothing synced, offline).
struct EmptyNote: View {
    var symbol: String
    var text: String
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: symbol).foregroundStyle(.secondary)
            Text(text).font(.subheadline).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Big number + unit, the Car-Thing-style readout.
struct Readout: View {
    var value: String
    var unit: String
    var caption: String? = nil
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text(value).font(.system(size: 40, weight: .semibold, design: .rounded)).monospacedDigit()
                Text(unit).font(.subheadline.weight(.medium)).foregroundStyle(.secondary)
            }
            if let caption { Text(caption).font(.caption).foregroundStyle(.secondary) }
        }
    }
}

struct SampleDataPill: View {
    var body: some View {
        Label("Sample data", systemImage: "sparkles")
            .font(.caption.weight(.semibold))
            .padding(.horizontal, 10).padding(.vertical, 5)
            .background(Theme.accent.opacity(0.18), in: Capsule())
            .foregroundStyle(Theme.accent)
    }
}

/// Soft gradient behind every screen so the material cards have something to sit on.
struct ScreenBackground: View {
    var body: some View {
        LinearGradient(colors: [Theme.accent.opacity(0.16), Color(.systemGroupedBackground)],
                       startPoint: .top, endPoint: .center)
            .ignoresSafeArea()
    }
}

extension Date {
    var relative: String {
        let f = RelativeDateTimeFormatter(); f.unitsStyle = .short
        return f.localizedString(for: self, relativeTo: Date())
    }
}

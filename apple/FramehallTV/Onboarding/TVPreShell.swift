import FramehallKit
import FramehallUI
import SwiftUI

/// The ten-foot version of the screens before the app: the form in a column on the left,
/// the hall filling the right side, everything inside the title-safe area.
struct TVPreShell<Content: View>: View {
    var context: String?
    let title: String
    var lead: String?
    var footer: String?
    @ViewBuilder var content: Content

    var body: some View {
        ZStack(alignment: .leading) {
            Backdrop(Image("Hall"), scrims: [.leading], alignment: .trailing)
                .ignoresSafeArea()
            ScrollView {
                VStack(alignment: .leading, spacing: Space.s12) {
                    HStack(alignment: .center, spacing: Space.s6) {
                        Wordmark()
                        if let context {
                            Text(context).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                        }
                    }
                    VStack(alignment: .leading, spacing: Space.s4) {
                        Text(title)
                            .textStyle(.display2)
                            .foregroundStyle(Color.fh.fg)
                            .fixedSize(horizontal: false, vertical: true)
                        if let lead {
                            Text(lead)
                                .textStyle(.bodyLarge)
                                .foregroundStyle(Color.fh.fgMuted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    content
                    if let footer {
                        Text(footer).textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
                    }
                }
                .frame(width: 860, alignment: .leading)
                .padding(.vertical, Space.s8)
            }
            .scrollClipDisabled()
        }
    }
}

#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Observation
    import SwiftUI

    /// What the PIN entry beside a profile holds.
    @MainActor
    @Observable
    final class PinEntryModel {
        var digits = ""
        var password = ""
        var locked: Bool
        var unlocked = false
        var pending = false
        var error: String?

        init(locked: Bool = false) {
            self.locked = locked
        }
    }

    /// The PIN entry in the picker, beside the chosen profile: dots and a keypad that works
    /// with touch, a hardware keyboard and the Siri Remote. After too many wrong PINs the
    /// profile is locked until the account password is confirmed.
    struct PinEntryPanel: View {
        let model: AppModel
        let profile: Profile
        let entry: PinEntryModel
        let layout: StageLayout
        let onSuccess: () -> Void
        let onCancel: () -> Void
        @FocusState private var focusedKey: String?

        private var m: StageLayout.Metrics { layout.metrics }
        private var titleSize: Double { max(22, m.headSize * 0.62) }
        private var bodySize: Double { max(15, m.nameSize * 0.82) }
        private var keySpacing: Double { layout.device == .phone ? 8 : max(12, m.gap * 0.4) }
        private var keyWidth: Double {
            let fit = (Double(layout.pinPanel.width) - 2 * keySpacing) / 3
            switch layout.device {
            case .tv: return min(fit, 150)
            case .pad: return min(fit, 104)
            case .phone: return min(fit, 112)
            }
        }
        private var keyHeight: Double {
            switch layout.device {
            case .tv: 84
            case .pad: 64
            case .phone: 50
            }
        }

        var body: some View {
            VStack(alignment: .leading, spacing: layout.device == .phone ? 14 : max(18, m.gap * 0.5)) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(entry.locked ? "\(profile.displayName) is locked" : "PIN for \(profile.displayName)")
                        .font(HallStage.mona(titleSize, weight: 650, width: 125))
                        .foregroundStyle(Color.fh.fg)
                        .accessibilityAddTraits(.isHeader)
                    Text(explanation)
                        .font(HallStage.mona(bodySize, weight: 450))
                        .foregroundStyle(Color.fh.fgMuted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let error = entry.error {
                    Text(error)
                        .font(HallStage.mona(bodySize, weight: 500))
                        .foregroundStyle(Color.fh.danger)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if entry.locked { unlock } else { pinPad }
            }
            #if os(tvOS)
                .onExitCommand(perform: onCancel)
                .focusSection()
            #endif
            .onAppear { focusedKey = entry.locked ? nil : "1" }
        }

        private var explanation: String {
            if entry.locked {
                return String(localized: "Too many wrong PINs. Confirm the account password to unlock this profile, then enter its PIN.")
            }
            if entry.unlocked { return String(localized: "Unlocked. Enter the profile's PIN.") }
            return String(localized: "Enter the \(Profile.pinLength)-digit PIN.")
        }

        // MARK: PIN

        private var pinPad: some View {
            VStack(alignment: .leading, spacing: keySpacing * 1.5) {
                dots
                Grid(horizontalSpacing: keySpacing, verticalSpacing: keySpacing) {
                    ForEach([["1", "2", "3"], ["4", "5", "6"], ["7", "8", "9"]], id: \.self) { row in
                        GridRow {
                            ForEach(row, id: \.self) { digit in
                                key(digit) { add(digit) }
                            }
                        }
                    }
                    // No OK key: the fourth digit checks the PIN.
                    GridRow {
                        Color.clear.frame(width: keyWidth, height: keyHeight).accessibilityHidden(true)
                        key("0") { add("0") }
                        key("delete", label: String(localized: "Delete"), systemImage: "delete.left") { delete() }
                            .disabled(entry.digits.isEmpty || entry.pending)
                    }
                }
                Button("Back to profiles", action: onCancel)
                    .buttonStyle(PinKeyStyle(height: keyHeight * 0.8, quiet: true))
                    .frame(width: keyWidth * 2 + keySpacing)
                    .focused($focusedKey, equals: "cancel")
            }
            #if os(iOS)
                .focusable()
                .focusEffectDisabled()
                .onKeyPress(phases: .down) { press in
                    if let digit = press.characters.first, digit.isASCII, digit.isNumber {
                        add(String(digit))
                        return .handled
                    }
                    switch press.key {
                    case .delete: delete()
                    case .return: submit()
                    case .escape: onCancel()
                    default: return .ignored
                    }
                    return .handled
                }
            #endif
        }

        private var dots: some View {
            let side = layout.device == .tv ? 26.0 : (layout.device == .pad ? 18.0 : 16.0)
            return HStack(spacing: side * 0.7) {
                ForEach(0..<Profile.pinLength, id: \.self) { index in
                    Circle()
                        .fill(index < entry.digits.count ? Color.fh.fg : Color.clear)
                        .overlay(Circle().strokeBorder(index < entry.digits.count ? Color.fh.fg : Color.fh.lineStrong, lineWidth: 2))
                        .frame(width: side, height: side)
                }
            }
            .frame(height: side * 1.6)
            .opacity(entry.pending ? 0.5 : 1)
            .accessibilityElement()
            .accessibilityLabel(Text(entry.pending ? "Checking the PIN" : "\(entry.digits.count) of \(Profile.pinLength) digits entered"))
        }

        private func key(
            _ id: String, label: String? = nil, systemImage: String? = nil, prominent: Bool = false,
            action: @escaping () -> Void
        ) -> some View {
            Button(action: action) {
                Group {
                    if let systemImage {
                        Image(systemName: systemImage)
                    } else {
                        Text(label ?? id).monospacedDigit()
                    }
                }
                .font(HallStage.mona(layout.device == .tv ? 34 : (layout.device == .pad ? 26 : 22), weight: 600))
            }
            .buttonStyle(PinKeyStyle(height: keyHeight, prominent: prominent))
            .frame(width: keyWidth)
            .focused($focusedKey, equals: id)
            .accessibilityLabel(Text(label ?? id))
        }

        private func add(_ digit: String) {
            guard entry.digits.count < Profile.pinLength, !entry.pending else { return }
            entry.digits += digit
            entry.error = nil
            guard entry.digits.count == Profile.pinLength else { return }
            // A moment for the last dot to fill before the check starts.
            entry.pending = true
            Task {
                try? await Task.sleep(for: .milliseconds(140))
                entry.pending = false
                submit()
            }
        }

        private func delete() {
            guard !entry.digits.isEmpty, !entry.pending else { return }
            entry.digits.removeLast()
        }

        private func submit() {
            guard !entry.pending, entry.digits.count == Profile.pinLength else { return }
            entry.pending = true
            entry.error = nil
            let digits = entry.digits
            Task {
                defer { entry.pending = false }
                do throws(FramehallError) {
                    try await model.select(profile, pin: digits, entersHome: false)
                    onSuccess()
                } catch {
                    entry.digits = ""
                    if error.code == "profile_locked" {
                        entry.locked = true
                    } else if error.code == "invalid_pin" {
                        entry.error = String(localized: "That PIN isn't right. Try again.")
                    } else {
                        entry.error = Messages.text(for: error)
                    }
                }
            }
        }

        // MARK: Locked

        private var unlock: some View {
            VStack(alignment: .leading, spacing: keySpacing * 1.5) {
                FormField(String(localized: "Account password"), text: Bindable(entry).password, kind: .password(new: false))
                    .onSubmit(confirmPassword)
                HStack(spacing: keySpacing) {
                    PendingButton(
                        String(localized: "Unlock"), size: layout.device == .tv ? .large : .medium, isPending: entry.pending,
                        pendingLabel: String(localized: "Checking password"), action: confirmPassword)
                    Button("Back to profiles", action: onCancel)
                        .fhButton(.secondary, size: layout.device == .tv ? .large : .medium)
                }
            }
            .frame(maxWidth: 520, alignment: .leading)
        }

        private func confirmPassword() {
            guard !entry.pending, !entry.password.isEmpty else { return }
            entry.pending = true
            entry.error = nil
            Task {
                defer { entry.pending = false }
                do throws(FramehallError) {
                    try await model.reauthenticate(password: entry.password)
                    entry.password = ""
                    entry.locked = false
                    entry.unlocked = true
                } catch {
                    entry.password = ""
                    entry.error = Messages.text(for: error)
                }
            }
        }
    }

    /// Keys of the PIN pad: raised surface, the focused key (TV) turns light.
    struct PinKeyStyle: ButtonStyle {
        var height: Double
        var prominent = false
        var quiet = false

        func makeBody(configuration: Configuration) -> some View {
            PinKeyBody(configuration: configuration, height: height, prominent: prominent, quiet: quiet)
        }
    }

    private struct PinKeyBody: View {
        let configuration: ButtonStyleConfiguration
        let height: Double
        let prominent: Bool
        let quiet: Bool
        @Environment(\.isFocused) private var isFocused
        @Environment(\.isEnabled) private var isEnabled
        @Environment(\.accessibilityReduceMotion) private var reduceMotion

        var body: some View {
            let shape = RoundedRectangle(cornerRadius: 6, style: .continuous)
            configuration.label
                .foregroundStyle(foreground)
                .frame(maxWidth: .infinity)
                .frame(height: height)
                .background(background, in: shape)
                .overlay(shape.strokeBorder(Color.fh.lineStrong, lineWidth: quiet && !isFocused ? 1 : 0))
                .opacity(isEnabled ? (configuration.isPressed ? 0.8 : 1) : 0.45)
                #if os(tvOS)
                    .scaleEffect(isFocused ? 1.06 : 1)
                    .shadow(color: .black.opacity(isFocused ? 0.6 : 0), radius: 18, y: 12)
                    .animation(reduceMotion ? nil : .fh(.fast), value: isFocused)
                #endif
                .contentShape(shape)
        }

        private var background: Color {
            #if os(tvOS)
                if isFocused { return Color.fh.fg }
            #endif
            if quiet { return Color.clear }
            return prominent ? Color.fh.accentSolid : Color.fh.surfaceRaised
        }

        private var foreground: Color {
            #if os(tvOS)
                if isFocused { return Color.fh.canvas }
            #endif
            if quiet { return Color.fh.fgMuted }
            return prominent ? Color.fh.accentFg : Color.fh.fg
        }
    }
#endif

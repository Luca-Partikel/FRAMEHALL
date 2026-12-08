#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    /// A labelled single-line input with description and error (DESIGN_SYSTEM §3, `TextField`
    /// and `PasswordField`). The error is linked to the field for VoiceOver; a secure field has
    /// a show and hide button.
    public struct FormField: View {
        public enum Kind: Sendable {
            case text
            /// Usernames, addresses, codes: no capitalisation, correction or spell check.
            case verbatim
            case password(new: Bool)
            case url
        }

        let label: String
        @Binding var text: String
        let kind: Kind
        let description: String?
        let error: String?
        let prompt: String?
        let externalFocus: Binding<Bool>?
        @State private var revealed = false
        @FocusState private var focused: Bool

        /// `isFocused` lets the screen move the keyboard between fields.
        public init(
            _ label: String, text: Binding<String>, kind: Kind = .text, prompt: String? = nil,
            description: String? = nil, error: String? = nil, isFocused: Binding<Bool>? = nil
        ) {
            self.label = label
            self._text = text
            self.kind = kind
            self.prompt = prompt
            self.description = description
            self.error = error
            self.externalFocus = isFocused
        }

        public var body: some View {
            VStack(alignment: .leading, spacing: Space.s2) {
                Text(label)
                    .textStyle(.bodySmall, weight: 500)
                    .foregroundStyle(Color.fh.fg)
                    .accessibilityHidden(true)
                input
                if let error {
                    Label {
                        Text(error)
                    } icon: {
                        Image(systemName: "exclamationmark.circle")
                    }
                    .textStyle(.bodySmall)
                    .foregroundStyle(Color.fh.danger)
                    .accessibilityHidden(true)
                } else if let description {
                    Text(description)
                        .textStyle(.caption)
                        .foregroundStyle(Color.fh.fgMuted)
                        .accessibilityHidden(true)
                }
            }
        }

        @ViewBuilder private var input: some View {
            HStack(spacing: Space.s2) {
                field
                    .focused($focused)
                    .textStyle(.body)
                    .foregroundStyle(Color.fh.fg)
                    .tint(Color.fh.accent)
                    .accessibilityLabel(Text(label))
                    .accessibilityHint(Text(error ?? description ?? ""))
                if case .password = kind {
                    Button {
                        revealed.toggle()
                    } label: {
                        Image(systemName: revealed ? "eye.slash" : "eye")
                            .foregroundStyle(Color.fh.fgMuted)
                            .frame(width: 44, height: 44)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(Text(revealed ? "Hide password" : "Show password"))
                    #if os(iOS)
                        .accessibilityAddTraits(revealed ? .isSelected : [])
                    #endif
                }
            }
            #if os(iOS)
                .padding(.leading, Space.s3)
                .padding(.trailing, isPassword ? 0 : Space.s3)
                .frame(minHeight: 48)
                .background(Color.fh.surfaceRaised, in: shape)
                .overlay {
                    shape.strokeBorder(borderColour, lineWidth: focused || error != nil ? 2 : 1)
                }
                .contentShape(shape)
                .onTapGesture { focused = true }
            #endif
            .onChange(of: focused) { _, value in
                if let externalFocus, externalFocus.wrappedValue != value { externalFocus.wrappedValue = value }
            }
            .onChange(of: externalFocus?.wrappedValue ?? false) { _, value in
                if focused != value { focused = value }
            }
            .onAppear {
                if externalFocus?.wrappedValue == true { focused = true }
            }
        }

        private var shape: RoundedRectangle {
            RoundedRectangle(cornerRadius: DesignTokens.Radius.md.value, style: .continuous)
        }

        private var borderColour: Color {
            if error != nil { return .fh.danger }
            return focused ? .fh.focus : .fh.lineStrong
        }

        private var isPassword: Bool {
            if case .password = kind { return true }
            return false
        }

        @ViewBuilder private var field: some View {
            let placeholder = Text(prompt ?? "").foregroundStyle(Color.fh.fgSubtle)
            switch kind {
            case .password(let new):
                Group {
                    if revealed {
                        TextField("", text: $text, prompt: placeholder)
                    } else {
                        SecureField("", text: $text, prompt: placeholder)
                    }
                }
                .textContentType(new ? .newPassword : .password)
                .autocorrectionDisabled()
                #if os(iOS)
                    .textInputAutocapitalization(.never)
                #endif
            case .verbatim:
                TextField("", text: $text, prompt: placeholder)
                    .textContentType(.username)
                    .autocorrectionDisabled()
                    #if os(iOS)
                        .textInputAutocapitalization(.never)
                    #endif
            case .url:
                TextField("", text: $text, prompt: placeholder)
                    .textContentType(.URL)
                    .autocorrectionDisabled()
                    #if os(iOS)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                    #endif
            case .text:
                TextField("", text: $text, prompt: placeholder)
            }
        }
    }
#endif

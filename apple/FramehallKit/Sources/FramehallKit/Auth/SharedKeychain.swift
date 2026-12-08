#if canImport(Security)
    import Foundation
    import Security
    import Synchronization

    /// Keychain calls for items every person on this device shares.
    ///
    /// The Apple TV app runs as the current Apple TV user (user-management entitlement
    /// `runs-as-current-user-with-user-independent-keychain`), so preferences such as the
    /// profile to open are kept per person. The sign-in, the server list and the pinned
    /// certificates stay shared with `kSecUseUserIndependentKeychain`: one sign-in per Apple
    /// TV, like the system's own apps. The protection is unchanged (this device only, after
    /// first unlock, never synchronised).
    ///
    /// On iPhone and iPad, and on an Apple TV build without the entitlement, the attribute
    /// is left out: the first call that the system refuses for a missing entitlement turns it
    /// off for the rest of the process.
    enum SharedKeychain {
        #if os(tvOS)
            private static let userIndependent = Atomic<Bool>(true)
        #endif

        /// Runs `call` with `query`, adding the user-independent attribute where it applies.
        static func status(_ query: [String: Any], _ call: ([String: Any]) -> OSStatus) -> OSStatus {
            #if os(tvOS)
                if userIndependent.load(ordering: .relaxed) {
                    var shared = query
                    shared[kSecUseUserIndependentKeychain as String] = true
                    let status = call(shared)
                    guard status == errSecMissingEntitlement else { return status }
                    userIndependent.store(false, ordering: .relaxed)
                }
            #endif
            return call(query)
        }
    }
#endif

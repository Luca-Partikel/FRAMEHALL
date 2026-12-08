import { ChevronsUpDown, Clapperboard, LogOut, UsersRound, Volume2 } from "lucide-react";
import { Button as AriaButton } from "react-aria-components";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate } from "react-router";

import { useMe, useProfiles, useSignOut } from "../api/auth";
import { withNext } from "../app/next-path";
import { setStartPreference, useStartPreference } from "../brand/preferences";
import { Avatar } from "../design-system/Avatar";
import { cx } from "../design-system/cx";
import { Menu, MenuItem, MenuSection, MenuSeparator, MenuTrigger } from "../design-system/Menu";
import { LanguageMenuSection } from "../i18n/LanguageMenu";

export interface AccountMenuProps {
  /** `full` in the sidebar, `compact` (avatar only) in the rail and the phone top bar. */
  variant?: "full" | "compact";
  placement?: "top start" | "bottom end" | "right bottom";
}

/**
 * The active profile and account, with switching profiles, what plays after sign-in on this
 * device, Studio's language, and signing out.
 */
export function AccountMenu({ variant = "full", placement = "top start" }: AccountMenuProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const location = useLocation();
  const me = useMe();
  const profiles = useProfiles();
  const signOut = useSignOut();
  const introOn = useStartPreference("intro");
  const soundOn = useStartPreference("sound");

  const user = me.data?.user;
  if (!user) return null;
  const profile = profiles.data?.find((candidate) => candidate.id === me.data?.session.profile_id);
  const name = profile?.display_name ?? user.username;

  return (
    <MenuTrigger>
      <AriaButton
        aria-label={variant === "compact" ? t("account.label", { name }) : undefined}
        className={cx(
          "flex cursor-default items-center gap-3 rounded-lg text-left outline-none",
          "transition-colors duration-(--duration-fast) ease-standard hover:bg-fill data-pressed:bg-fill-pressed",
          "data-focus-visible:ring-2 data-focus-visible:ring-focus",
          variant === "full" ? "w-full px-3 py-2.5" : "p-1.5",
        )}
      >
        <Avatar name={name} picture={profile?.avatar} size={variant === "full" ? "md" : "sm"} />
        {variant === "full" && (
          <>
            <span className="flex min-w-0 flex-1 flex-col">
              <span className="truncate text-body font-medium text-fg">{name}</span>
              <span className="truncate text-caption text-fg-muted">
                {user.username} · {t(`account.roles.${user.role}`)}
              </span>
            </span>
            <ChevronsUpDown aria-hidden="true" className="size-4 shrink-0 text-fg-subtle" />
          </>
        )}
      </AriaButton>
      <Menu
        placement={placement}
        onAction={(key) => {
          if (key === "switch") {
            void navigate(withNext("/profiles", location.pathname + location.search));
          } else if (key === "sign-out") {
            signOut.mutate(undefined, {
              onSettled: () => void navigate("/sign-in", { replace: true }),
            });
          }
        }}
      >
        <MenuItem id="switch" icon={<UsersRound aria-hidden="true" />}>
          {t("account.switchProfile")}
        </MenuItem>
        <MenuSeparator />
        <MenuSection
          title={t("account.afterSignIn")}
          selectionMode="multiple"
          selectedKeys={[...(introOn ? ["intro"] : []), ...(soundOn ? ["sound"] : [])]}
          onSelectionChange={(keys) => {
            const on = (key: string) => keys === "all" || keys.has(key);
            setStartPreference("intro", on("intro"));
            setStartPreference("sound", on("sound"));
          }}
        >
          <MenuItem id="intro" icon={<Clapperboard aria-hidden="true" />}>
            {t("account.playIntro")}
          </MenuItem>
          <MenuItem id="sound" icon={<Volume2 aria-hidden="true" />}>
            {t("account.playSound")}
          </MenuItem>
        </MenuSection>
        <MenuSeparator />
        <LanguageMenuSection />
        <MenuSeparator />
        <MenuItem id="sign-out" tone="danger" icon={<LogOut aria-hidden="true" />}>
          {t("common.signOut")}
        </MenuItem>
      </Menu>
    </MenuTrigger>
  );
}

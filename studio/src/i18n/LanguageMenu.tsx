import { Languages } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "../design-system/Button";
import { Menu, MenuItem, MenuSection, MenuTrigger } from "../design-system/Menu";
import { chooseLanguage } from "./index";
import { LANGUAGE_NAMES, LANGUAGES, type LanguageChoice, useLanguageChoice } from "./languages";

const KEY_PREFIX = "language:";

function choiceOf(key: string | number | undefined): LanguageChoice | undefined {
  if (typeof key !== "string" || !key.startsWith(KEY_PREFIX)) return undefined;
  const value = key.slice(KEY_PREFIX.length);
  return value === "system" || (LANGUAGES as readonly string[]).includes(value)
    ? (value as LanguageChoice)
    : undefined;
}

/**
 * The language choices as a menu section: the device's language, then each language under
 * its own name. Fits into any `Menu`; the choice applies at once and stays on this browser.
 */
export function LanguageMenuSection() {
  const { t } = useTranslation();
  const choice = useLanguageChoice();
  return (
    <MenuSection
      title={t("language.label")}
      selectionMode="single"
      disallowEmptySelection
      selectedKeys={[`${KEY_PREFIX}${choice}`]}
      onSelectionChange={(keys) => {
        const [key] = keys === "all" ? [] : [...keys];
        const next = choiceOf(key);
        if (next) chooseLanguage(next);
      }}
    >
      <MenuItem id={`${KEY_PREFIX}system`}>{t("language.system")}</MenuItem>
      {LANGUAGES.map((language) => (
        <MenuItem
          key={language}
          id={`${KEY_PREFIX}${language}`}
          textValue={LANGUAGE_NAMES[language]}
        >
          <span lang={language}>{LANGUAGE_NAMES[language]}</span>
        </MenuItem>
      ))}
    </MenuSection>
  );
}

/** A small language button for screens before sign-in, where there is no account menu. */
export function LanguageSwitch({ className }: { className?: string }) {
  const { t, i18n } = useTranslation();
  const name = LANGUAGE_NAMES[i18n.language === "de" ? "de" : "en"];
  return (
    <MenuTrigger>
      <Button
        variant="ghost"
        size="sm"
        icon={<Languages aria-hidden="true" />}
        aria-label={t("language.choose", { language: name })}
        className={className}
      >
        {name}
      </Button>
      <Menu placement="top end">
        <LanguageMenuSection />
      </Menu>
    </MenuTrigger>
  );
}

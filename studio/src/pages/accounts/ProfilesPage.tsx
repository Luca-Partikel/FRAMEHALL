import { useTranslation } from "react-i18next";

import { useMe } from "../../api/auth";
import { usePermissions } from "../../api/permissions";
import { usePageTitle } from "../../app/use-page-title";
import { PageHeader } from "../PageHeader";
import { ProfileList } from "./ProfileList";

/** The signed-in account's profiles. */
export function ProfilesPage() {
  const { t } = useTranslation();
  usePageTitle(t("accounts.profiles.pageTitle"));
  const me = useMe();
  const permissions = usePermissions();
  const role = me.data?.user.role;
  return (
    <>
      <PageHeader
        title={t("accounts.profiles.title")}
        description={<p>{t("accounts.profiles.description")}</p>}
      />
      <div className="max-w-3xl">
        {role && (
          <ProfileList
            ownerRole={role}
            canRestrict={permissions?.has("profiles.restrict") ?? false}
          />
        )}
      </div>
    </>
  );
}

import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import { keys } from "@/api/queries";
import type { Me, Profile } from "@/api/types";
import { ProfilePage } from "@/features/profile/ProfilePage";
import { I18nProvider } from "@/i18n";

const profile: Profile = {
  source: "oidc",
  fresh: true,
  sub: "8f1c2d",
  name: "Erika Muster",
  username: "erika",
  given_name: "Erika",
  family_name: "Muster",
  email: "erika@example.org",
  email_verified: true,
  locale: "de",
  zoneinfo: null,
  phone_number: null,
  phone_number_verified: null,
  groups: [],
  roles: ["finance", "work-user"],
  work_role: "work-user",
  issuer: "https://login.example.org/realms/papaia",
  account_url: "https://login.example.org/realms/papaia/account",
  signed_in_at: "2026-11-21T08:00:00Z",
  updated_at: null,
  session_started_at: "2026-11-21T08:00:05Z",
  session_expires_at: "2026-11-21T20:00:05Z",
};

function setup(data: Profile) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.profile, data);
  client.setQueryData(keys.me, { name: data.name, email: data.email ?? "", csrf_token: "token-1" } as Me);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <MemoryRouter>
          <ProfilePage />
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("ProfilePage", () => {
  it("signs out with the form of the frame", () => {
    setup(profile);
    const form = screen.getByRole("button", { name: "Abmelden" }).closest("form");
    expect(form).toHaveAttribute("method", "post");
    expect(form).toHaveAttribute("action", "/auth/logout");
    expect(form?.querySelector('input[type="hidden"][name="pk_csrf"]')).toHaveValue("token-1");
  });

  it("shows the person as the identity provider knows them", () => {
    setup(profile);
    // The title stands in the page header of the kit's frame.
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
    expect(screen.getByText(/aus dem Konto bei login\.example\.org/)).toBeInTheDocument();

    const person = screen.getByRole("region", { name: "Persönliche Angaben" });
    expect(within(person).getByText("Muster")).toBeInTheDocument();
    expect(within(person).getByText("Deutsch")).toBeInTheDocument();
    expect(within(person).getByText("bestätigt")).toBeInTheDocument();
    // Empty claims get no line.
    expect(within(person).queryByText("Telefon")).not.toBeInTheDocument();

    const roles = screen.getByRole("list", { name: "Rollen" });
    expect(within(roles).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "finance",
      "work-user",
    ]);

    const manage = screen.getByRole("link", { name: "Konto verwalten" });
    expect(manage).toHaveAttribute("href", profile.account_url);
    expect(manage).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("says when it shows the copy from the sign-in", () => {
    setup({ ...profile, fresh: false, email_verified: false });
    expect(screen.getByRole("status")).toHaveTextContent("antwortet gerade nicht");
    expect(screen.getAllByText("nicht bestätigt").length).toBeGreaterThan(0);
  });

  it("has no account link with the dev sign-in", () => {
    setup({ ...profile, source: "dev", issuer: null, account_url: null, username: null });
    expect(screen.getByText(/Lokale Entwicklung/)).toBeInTheDocument();
    expect(screen.getByText("keiner (Entwicklung)")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Konto verwalten" })).not.toBeInTheDocument();
  });
});

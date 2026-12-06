import { type ComponentType, Fragment, type ReactNode } from "react";
import { NavLink, useNavigate } from "react-router";
import {
  Bot,
  ClipboardList,
  Code2,
  FolderKanban,
  FolderTree,
  LayoutDashboard,
  Monitor,
  Network,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Users,
  Workflow,
} from "lucide-react";

import { useAuth } from "../auth/context";
import { useHome } from "../platform/home";
import { useLlmStatus } from "../platform/llmStatus";

export type AppSidebarProps = {
  projectId?: string;
  teamId?: string;
  projectName?: string;
  teamName?: string;
  /** When set, the workspace sub-menu is rendered against this base path. */
  workspaceBasePath?: string;
  /** Show the user / sign-out footer (hidden when the page header already has it). */
  showUser?: boolean;
};

type NavItem = {
  label: string;
  icon: ComponentType<{ className?: string }>;
  to: string;
  end?: boolean;
  /** Trailing dot, used to flag that the platform still needs configuring. */
  badge?: "warn";
};

type NavGroup = { label: string; items: NavItem[] };

/** Plan 10 A9: the loop first (plan -> build -> prove -> review), then the tools a human steps
 * in with, then the record. */
function workspaceNav(base: string): NavGroup[] {
  return [
    // Plan 14 E2: four entries. Files, Repository and Terminal are tabs of Code; Commands and
    // Audit are tabs of Workspace settings ("Settings" alone is the platform's, above).
    {
      label: "Workspace",
      items: [
        { label: "Floor", icon: Network, to: `${base}/floor` },
        { label: "Code", icon: Code2, to: `${base}/code` },
        { label: "Preview", icon: Monitor, to: `${base}/preview` },
        { label: "Workspace settings", icon: SlidersHorizontal, to: `${base}/settings` },
      ],
    },
    // Temporary until E3 (the Floor becomes the index) and E4/E5 (Spec, Agent and Verify fold
    // into the work).
    {
      label: "Work",
      items: [
        { label: "Overview", icon: LayoutDashboard, to: base, end: true },
        { label: "Spec", icon: ClipboardList, to: `${base}/spec` },
        { label: "Agent", icon: Bot, to: `${base}/agents` },
        { label: "Verify", icon: ShieldCheck, to: `${base}/verify` },
      ],
    },
  ];
}

const TOP_NAV: NavItem[] = [
  { label: "Dashboard", icon: LayoutDashboard, to: "/", end: true },
  { label: "Projects", icon: FolderKanban, to: "/projects", end: true },
  { label: "Settings", icon: Settings, to: "/settings", end: true },
];

export function AppSidebar({
  projectId,
  teamId,
  projectName,
  teamName,
  workspaceBasePath,
  showUser = true,
}: AppSidebarProps) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  // Skipping first-run setup persists, so this dot is the standing reminder that agent runs
  // are still blocked. The sidebar is on every page, which makes it the cheapest place for it.
  const { state: llmState } = useLlmStatus();
  // Plan 13 D4: with one project and one team there is nothing to choose between, so the
  // hierarchy stays out of sight ("/" and "Projects" already lead to the team's workspaces).
  const singleTeam = useHome().home.mode === "single";

  async function handleLogout() {
    await logout();
    navigate("/login", { replace: true });
  }

  return (
    <aside className="flex shrink-0 flex-col border-b border-line bg-panel px-3 py-4 lg:sticky lg:top-0 lg:h-screen lg:w-[240px] lg:border-b-0 lg:border-r">
      <NavLink to="/" className="mb-4 flex items-center gap-3 px-2">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-primary text-white">
          <Workflow className="h-5 w-5" aria-hidden="true" />
        </div>
        <span className="text-xs font-semibold uppercase tracking-[0.18em] text-primary">
          Enigma
        </span>
      </NavLink>

      <nav aria-label="Main" className="flex flex-1 flex-col gap-1 overflow-y-auto">
        <SectionLabel>Menu</SectionLabel>
        {TOP_NAV.map((item) => (
          <SidebarLink
            key={item.label}
            item={
              item.to === "/settings" && llmState === "unconfigured"
                ? { ...item, badge: "warn" }
                : item
            }
          />
        ))}

        {projectId && !singleTeam && (
          <>
            <SectionLabel>Project</SectionLabel>
            <SidebarLink
              item={{
                label: projectName ?? "Current project",
                icon: FolderTree,
                to: `/projects/${projectId}`,
                end: true,
              }}
            />
          </>
        )}

        {projectId && teamId && !singleTeam && (
          <>
            <SectionLabel>Team</SectionLabel>
            <SidebarLink
              item={{
                label: teamName ?? "Current team",
                icon: Users,
                to: `/projects/${projectId}/teams/${teamId}`,
                end: true,
              }}
            />
          </>
        )}

        {workspaceBasePath &&
          workspaceNav(workspaceBasePath).map((group) => (
            <Fragment key={group.label}>
              <SectionLabel>{group.label}</SectionLabel>
              {group.items.map((item) => (
                <SidebarLink key={item.label} item={item} />
              ))}
            </Fragment>
          ))}
      </nav>

      {showUser && user && (
        <div className="mt-4 border-t border-line pt-4">
          <p className="truncate px-2 text-sm font-medium text-ink">
            {user.name ?? user.email}
          </p>
          <button
            type="button"
            onClick={() => void handleLogout()}
            className="mt-1 w-full rounded-md px-2 py-1 text-left text-sm text-body transition hover:bg-line"
          >
            Sign out
          </button>
        </div>
      )}
    </aside>
  );
}

function SidebarLink({ item }: { item: NavItem }) {
  const { label, icon: Icon, to, end, badge } = item;
  return (
    <NavLink
      to={to}
      end={end}
      // Plan 14 E1: white on primary is ~3.5:1, below WCAG's 4.5:1 for 14 px text. Ink carries the
      // text; the brand colour stays as the bar on the left.
      className={({ isActive }) =>
        `relative flex items-center gap-3 rounded-md px-3 py-2 text-sm transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
          isActive
            ? "bg-ink text-white"
            : "text-body hover:bg-white hover:text-ink"
        }`
      }
    >
      {({ isActive }) => (
        <>
          {isActive && (
            <span
              className="absolute inset-y-1.5 left-0 w-1 rounded-r bg-primary"
              aria-hidden="true"
            />
          )}
          <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span className="truncate">{label}</span>
          {badge === "warn" && (
            <>
              <span className="ml-auto h-1.5 w-1.5 shrink-0 rounded-full bg-warn" aria-hidden="true" />
              <span className="sr-only">(no language model configured)</span>
            </>
          )}
        </>
      )}
    </NavLink>
  );
}

function SectionLabel({ children }: { children: ReactNode }) {
  return (
    <p className="mt-4 px-3 pb-1 text-[11px] font-semibold uppercase tracking-[0.14em] text-muted first:mt-0">
      {children}
    </p>
  );
}

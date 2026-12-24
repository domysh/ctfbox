import { AppShell, Button, Container, Group, LoadingOverlay, Title } from "@mantine/core";
import { useQueryClient } from "@tanstack/react-query";
import { ReactNode, useEffect } from "react";
import { Link } from "react-router-dom";
import { AdminPage } from "../pages/AdminPage";
import { RulesContent } from "../pages/RulesContent";
import { ScoreboardPage } from "../pages/ScoreboardPage";
import { ScoreboardTeamDetail } from "../pages/ScoreboardTeamDetail";
import { useAdminAccess } from "../scripts/admin";
import { useStatusQuery } from "../scripts/query";
import { useGlobalState } from "../scripts/utils";
import { NotFoundContent } from "./NotFoundContent";

const PAGES = {
    rules: <RulesContent />,
    scoreboard: <ScoreboardPage />,
    "scoreboard-team": <ScoreboardTeamDetail />,
    admin: <AdminPage />,
    "not-found": <NotFoundContent />,
} satisfies Record<string, ReactNode>;

type Page = keyof typeof PAGES;

const NavButton = ({ to, active, color = "cyan", children }: {
    to: string;
    active: boolean;
    color?: string;
    children: ReactNode;
}) => (
    <Button component={Link} to={to} color={color} variant={active ? "filled" : "outline"}>
        {children}
    </Button>
);

export const MainLayout = ({ page }: { page: Page }) => {
    const { headerComponents, loading } = useGlobalState();
    // The control room button only exists for whoever is connected through an
    // admin VPN profile: to everybody else the page simply is not there.
    const isAdmin = useAdminAccess().data?.admin;

    // The scoreboard moves when a round ends, and when it is frozen or revealed.
    const queryClient = useQueryClient();
    const { current_round, scoreboard_frozen, freeze_round } = useStatusQuery().data ?? {};
    useEffect(() => {
        queryClient.invalidateQueries({ queryKey: ["scoreboard"] });
    }, [queryClient, current_round, scoreboard_frozen, freeze_round]);

    return (
        <AppShell header={{ height: 60 }} padding="md">
            <AppShell.Header>
                <Group h="100%" px="md" gap="md" wrap="nowrap">
                    <Group gap={5} wrap="nowrap" flex={1}>
                        <img src="/logo.png" alt="CTFBox Logo" width={40} height={40} />
                        <Title order={2}>CTFBox</Title>
                    </Group>
                    {headerComponents}
                    <NavButton to="/rules" active={page === "rules"}>
                        Rules
                    </NavButton>
                    <NavButton to="/scoreboard" active={page === "scoreboard"}>
                        Scoreboard
                    </NavButton>
                    {isAdmin && (
                        <NavButton to="/admin" active={page === "admin"} color="grape">
                            Admin
                        </NavButton>
                    )}
                </Group>
            </AppShell.Header>
            <AppShell.Main style={{ position: "relative" }}>
                <LoadingOverlay
                    visible={loading}
                    zIndex={1000}
                    overlayProps={{ blur: 2 }}
                    loaderProps={{ size: "xl", color: "cyan" }}
                />
                <Container fluid>{PAGES[page]}</Container>
            </AppShell.Main>
        </AppShell>
    );
};

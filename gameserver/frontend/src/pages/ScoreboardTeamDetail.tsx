import { ActionIcon, Box, Group, Space, Text, Title } from "@mantine/core";
import { LineChart } from "@mantine/charts";
import { useEffect, useMemo, useRef, useState } from "react";
import { FaHashtag } from "react-icons/fa6";
import { IoMdArrowRoundBack } from "react-icons/io";
import { MdGroups } from "react-icons/md";
import { Link, useParams } from "react-router-dom";
import { NotFoundContent } from "../components/NotFoundContent";
import { RoundCounter } from "../components/RoundCounter";
import { ScoreboardRow, ScoreboardTable } from "../components/ScoreboardTable";
import { useScoreboardQuery, useStatusQuery, useTeamQuery } from "../scripts/query";
import {
    chartDomain,
    seriesColor,
    scoreBoardSortFunction,
    useBrushRange,
    useGlobalState,
    usePageLoading,
} from "../scripts/utils";

const ROUNDS_PER_PAGE = 20;

/** The position and the name of the team, up in the header of the site. */
const TeamHeader = ({ position, name }: { position?: number; name: string }) => (
    <Group gap="md" mr="md" wrap="nowrap">
        <Group gap="xs" wrap="nowrap" fw="bold">
            <FaHashtag size={20} />
            {position ?? "?"}
        </Group>
        <Group gap="xs" wrap="nowrap" fw="bold">
            <MdGroups size={20} />
            {name}
        </Group>
        <ActionIcon component={Link} to="/scoreboard" variant="filled" color="cyan" size="lg" aria-label="Back to the scoreboard">
            <IoMdArrowRoundBack size={24} />
        </ActionIcon>
    </Group>
);

/** Asks for more rows as soon as it scrolls into view. */
const LoadMore = ({ onVisible }: { onVisible: () => void }) => {
    const ref = useRef<HTMLDivElement>(null);
    useEffect(() => {
        const observer = new IntersectionObserver(([entry]) => {
            if (entry.isIntersecting) onVisible();
        });
        observer.observe(ref.current!);
        return () => observer.disconnect();
    }, [onVisible]);
    return (
        <Text ref={ref} py="md" ta="center" size="sm" c="dimmed">
            Loading more rounds...
        </Text>
    );
};

export const ScoreboardTeamDetail = () => {
    const { teamId = "" } = useParams();
    const history = useTeamQuery(teamId);
    const status = useStatusQuery();
    const scoreboard = useScoreboardQuery();
    const setHeaderComponents = useGlobalState((state) => state.setHeaderComponents);
    const [visible, setVisible] = useState(ROUNDS_PER_PAGE);

    const team = status.data?.teams.find((team) => String(team.id) === teamId);
    const notFound = status.data != null && !team;
    const failed = [history, status].some((query) => query.isError && !query.data);
    const loaded = history.data && team;
    usePageLoading(!loaded && !notFound && !failed);

    const position = useMemo(() => {
        const ranking = [...(scoreboard.data?.scores ?? [])].sort(scoreBoardSortFunction);
        return ranking.findIndex((scores) => scores.team === team?.host) + 1 || undefined;
    }, [scoreboard.data, team]);

    const name = team?.name;
    useEffect(() => {
        if (name) setHeaderComponents(<TeamHeader position={position} name={name} />);
        return () => setHeaderComponents(null);
    }, [position, name, setHeaderComponents]);

    // Oldest first for the chart, newest first for the table.
    const rounds = useMemo(
        () => [...(history.data ?? [])].sort((a, b) => a.round - b.round),
        [history.data],
    );
    const chartRows = useMemo(
        () =>
            rounds.map(({ round, score }) => ({
                round,
                ...Object.fromEntries(
                    score.services.map((service) => [service.service, service.final_score.toFixed(2)]),
                ),
            })),
        [rounds],
    );
    const domain = useMemo(
        () => chartDomain(rounds.flatMap(({ score }) => score.services.map((service) => service.final_score))),
        [rounds],
    );
    const brushRange = useBrushRange(chartRows.length);

    if (notFound) return <NotFoundContent />;
    if (failed) return <Box>Error loading team data. Please try again.</Box>;
    if (!loaded || !status.data) return null;

    const { services } = status.data;

    return (
        <Box>
            <Title order={1} mb="60px" mt="xs">
                {team.name} Scoreboard
            </Title>
            <LineChart
                key={chartRows.length}
                withBrush={chartRows.length > 1}
                brushProps={{ height: 20, ...brushRange }}
                yAxisProps={{ domain }}
                connectNulls
                data={chartRows}
                dataKey="round"
                yAxisLabel="Points"
                xAxisLabel="Round"
                series={services.map(({ name }, index) => ({ name, color: seriesColor(index) }))}
                withLegend
                legendProps={{ verticalAlign: "bottom" }}
                curveType="linear"
                h={450}
            />

            <RoundCounter />
            <Space h="lg" />

            <ScoreboardTable services={services}>
                {[...rounds]
                    .reverse()
                    .slice(0, visible)
                    .map(({ round, score }) => (
                        <ScoreboardRow key={round} label={round} scores={score} team={team} services={services} />
                    ))}
            </ScoreboardTable>
            {visible < rounds.length && (
                // A new one per page: still in view, it asks again.
                <LoadMore key={visible} onVisible={() => setVisible(visible + ROUNDS_PER_PAGE)} />
            )}
        </Box>
    );
};

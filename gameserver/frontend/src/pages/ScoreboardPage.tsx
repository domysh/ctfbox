import { Box, Paper, Space, Title } from "@mantine/core";
import { ChartTooltipProps, LineChart } from "@mantine/charts";
import { memo, useMemo } from "react";
import { GameBanners } from "../components/GameBanners";
import { RoundCounter } from "../components/RoundCounter";
import { ScoreboardRow, ScoreboardTable } from "../components/ScoreboardTable";
import {
    TeamScores,
    useChartQuery,
    useScoreboardQuery,
    useStatusQuery,
    useTeamSolver,
} from "../scripts/query";
import {
    chartDomain,
    seriesColor,
    scoreBoardSortFunction,
    useBrushRange,
    usePageLoading,
} from "../scripts/utils";

const TOP_TEAMS = 10;

const ChartTooltip = memo(({ label, payload }: ChartTooltipProps) => {
    const teamSolver = useTeamSolver();
    if (!payload) return null;

    return (
        <Paper px="md" py="sm" withBorder shadow="md" radius="md" style={{ zIndex: 2 }}>
            <Box fw={400}>Round {label}</Box>
            <Space h="md" />
            <b>Top {TOP_TEAMS} Teams:</b>
            {[...payload]
                .sort((a, b) => Number(b.value) - Number(a.value))
                .slice(0, TOP_TEAMS)
                .map((item) => (
                    <Box key={item.dataKey}>
                        <span style={{ color: item.color }}>
                            {teamSolver(atob(item.name))?.name}
                        </span>
                        : {item.value} points
                    </Box>
                ))}
        </Paper>
    );
});

const NOTHING_YET = {
    stolen_flags: 0,
    lost_flags: 0,
    offensive_points: 0,
    defensive_points: 0,
    sla: 0,
    score: 0,
    final_score: 0,
    ticks_up: 0,
    ticks_down: 0,
    put_flag: 0,
    put_flag_msg: "",
    get_flag: 0,
    get_flag_msg: "",
    sla_check: 0,
    sla_check_msg: "",
    diff_stolen_flags: 0,
    diff_lost_flags: 0,
    diff_offensive_points: 0,
    diff_defensive_points: 0,
    diff_sla: 0,
    diff_score: 0,
    diff_final_score: 0,
};

export const ScoreboardPage = () => {
    const chart = useChartQuery();
    const scoreboard = useScoreboardQuery();
    const status = useStatusQuery();
    const teamSolver = useTeamSolver();

    const { teams, services } = status.data ?? {};

    // A failed refresh is not worth hiding what is already on screen.
    const loaded = chart.data && scoreboard.data && status.data;
    const failed = [chart, scoreboard, status].some((query) => query.isError && !query.data);
    usePageLoading(!loaded && !failed);

    // A team address has dots in it, which the chart reads as a path: the
    // names of the series are encoded.
    const series = useMemo(
        () =>
            [...(teams ?? [])]
                .sort((a, b) => a.host.localeCompare(b.host))
                .map((team) => ({
                    label: team.name,
                    color: team.nop ? "grey" : seriesColor(team.id),
                    name: btoa(team.host),
                })),
        [teams],
    );
    const chartRows = useMemo(
        () =>
            (chart.data ?? []).map(({ round, scores }) => ({
                round,
                ...Object.fromEntries(scores.map(({ team, score }) => [btoa(team), score.toFixed(2)])),
            })),
        [chart.data],
    );
    const domain = useMemo(
        () => chartDomain((chart.data ?? []).flatMap(({ scores }) => scores.map(({ score }) => score))),
        [chart.data],
    );
    const brushRange = useBrushRange(chartRows.length);

    // Before the first round there is no ranking: every team starts empty.
    const ranking = useMemo((): TeamScores[] => {
        if (scoreboard.data?.scores.length)
            return [...scoreboard.data.scores].sort(scoreBoardSortFunction);
        return [...(teams ?? [])]
            .sort((a, b) => a.id - b.id)
            .map((team) => ({
                team: team.host,
                score: 0,
                services: (services ?? []).map(({ name }) => ({ service: name, ...NOTHING_YET })),
            }));
    }, [scoreboard.data, teams, services]);

    if (failed) return <Box>Error loading scoreboard data. Please try again.</Box>;
    if (!loaded || !services) return null;

    return (
        <Box>
            <Title order={1} mb="lg" mt="xs">
                Scoreboard
            </Title>
            <GameBanners />
            <Space h="40px" />
            <LineChart
                key={chartRows.length}
                connectNulls
                data={chartRows}
                yAxisProps={{ domain }}
                dataKey="round"
                yAxisLabel="Points"
                xAxisLabel="Round"
                series={series}
                tooltipProps={{
                    content: ({ label, payload }) => <ChartTooltip label={label} payload={payload} />,
                }}
                withLegend
                legendProps={{ verticalAlign: "bottom" }}
                curveType="linear"
                h={450}
                withBrush={chartRows.length > 1}
                brushProps={{ height: 20, ...brushRange }}
            />

            <RoundCounter />
            <Space h="lg" />
            <ScoreboardTable services={services} withLogo>
                {ranking.map((scores, position) => {
                    const team = teamSolver(scores.team);
                    return (
                        <ScoreboardRow
                            key={scores.team}
                            label={position + 1}
                            scores={scores}
                            team={team}
                            services={services}
                            withLogo
                            to={team && `/scoreboard/team/${team.id}`}
                        />
                    );
                })}
            </ScoreboardTable>
        </Box>
    );
};

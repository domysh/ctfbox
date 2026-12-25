import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

/** Where the game server is: next to the page, unless this is a dev server.
 *  The control room only answers through an admin VPN profile, so working on it
 *  takes VITE_API_URL=http://10.10.0.1. */
export const API_URL: string =
    import.meta.env.VITE_API_URL ??
    (import.meta.env.DEV ? "http://127.0.0.1:8888" : "");

const getJson = async <T,>(path: string): Promise<T> => {
    const response = await fetch(API_URL + path);
    if (!response.ok) throw new Error(`${path}: ${response.statusText}`);
    return response.json();
};

export type TeamStatusInfo = {
    id: number;
    name: string;
    shortname: string;
    host: string;
    image: string;
    nop: boolean;
    banned?: boolean;
};

type Status = {
    teams: TeamStatusInfo[];
    services: { name: string; enabled?: boolean; weight?: number }[];
    start_grace: string;
    start: string;
    end?: string;
    roundTime: number;
    flag_expire_ticks: number;
    submitter_flags_limit: number;
    /** Seconds between two submissions from the same team, as the server
     *  stores it (`submission_timeout` in config.json). Null when the
     *  organizers set no limit at all. */
    submitter_rate_limit: number | null;
    current_round: number;
    flag_regex: string;
    init_service_points: number;
    scoreboard_frozen: boolean;
    scoreboard_freeze_time: string | null;
    freeze_round: number;
    game_paused: boolean;
    network_state: string;
};

export type TeamServiceScore = {
    service: string;
    stolen_flags: number;
    lost_flags: number;
    sla: number;
    score: number;
    ticks_up: number;
    ticks_down: number;
    put_flag: number;
    put_flag_msg: string;
    get_flag: number;
    get_flag_msg: string;
    offensive_points: number;
    defensive_points: number;
    sla_check: number;
    sla_check_msg: string;
    final_score: number;
    diff_stolen_flags: number;
    diff_lost_flags: number;
    diff_offensive_points: number;
    diff_defensive_points: number;
    diff_sla: number;
    diff_score: number;
    diff_final_score: number;
};

export type TeamScores = {
    team: string;
    score: number;
    services: TeamServiceScore[];
};

type Scoreboard = {
    round: number;
    frozen: boolean;
    freeze_round: number;
    scores: TeamScores[];
};

export type PublicAnnouncement = {
    id: number;
    at: string;
    title: string;
    body: string;
    severity: string;
};

type TeamScoreboardDetails = {
    round: number;
    score: TeamScores;
}[];

type ChartInfo = {
    round: number;
    scores: {
        team: string;
        score: number;
    }[];
}[];

export const useStatusQuery = () =>
    useQuery({
        queryKey: ["status"],
        queryFn: () => getJson<Status>("/api/status"),
        refetchInterval: 1000 * 3,
        refetchIntervalInBackground: true,
        staleTime: 1000 * 3,
    });

export const useScoreboardQuery = () =>
    useQuery({
        queryKey: ["scoreboard"],
        queryFn: () => getJson<Scoreboard>("/api/scoreboard"),
    });

export const useTeamQuery = (teamId: string) =>
    useQuery({
        queryKey: ["scoreboard", "team", teamId],
        queryFn: () => getJson<TeamScoreboardDetails>(`/api/team/${teamId}`),
    });

export const useChartQuery = () =>
    useQuery({
        queryKey: ["scoreboard", "chart"],
        queryFn: () => getJson<ChartInfo>("/api/chart"),
    });

export const useAnnouncementsQuery = () =>
    useQuery({
        queryKey: ["announcements"],
        queryFn: () => getJson<PublicAnnouncement[]>("/api/announcements"),
        refetchInterval: 1000 * 15,
    });

/** Finds a team from the address of its vulnbox. */
export const useTeamSolver = () => {
    const teams = useStatusQuery().data?.teams;
    return useMemo(() => {
        const byHost = new Map(teams?.map((team) => [team.host, team]));
        return (host: string) => byHost.get(host);
    }, [teams]);
};

/** The name of a team from its id; `nobody` is what a negative one means. */
export const useTeamName = (nobody = "-") => {
    const teams = useStatusQuery().data?.teams;
    return useMemo(() => {
        const names = new Map(teams?.map((team) => [team.id, team.name]));
        return (id: number) =>
            id < 0 ? nobody : (names.get(id) ?? `Team ${id}`);
    }, [teams, nobody]);
};

/** Every team, ready for a Select. */
export const useTeamOptions = () =>
    (useStatusQuery().data?.teams ?? []).map((team) => ({
        value: String(team.id),
        label: `${team.id} — ${team.name}`,
    }));

import { Badge, Box, Group, Progress, Text } from "@mantine/core";
import { ReactNode, useEffect, useState } from "react";
import { useStatusQuery } from "../scripts/query";
import { formatDate, secondDurationToString } from "../scripts/time";

const Line = ({ left, right }: { left: ReactNode; right: ReactNode }) => (
    <Group justify="space-between">
        <Text size="md">{left}</Text>
        <Text size="md">{right}</Text>
    </Group>
);

export const RoundCounter = () => {
    const status = useStatusQuery().data;
    const [now, setNow] = useState(() => Date.now());
    useEffect(() => {
        const timer = setInterval(() => setNow(Date.now()), 1000);
        return () => clearInterval(timer);
    }, []);

    if (!status) return <Progress size="lg" color="red" value={0} />;

    const start = Date.parse(status.start);
    const startGrace = Date.parse(status.start_grace);
    const started = start <= now;
    const ended = status.end != null && Date.parse(status.end) <= now;

    // A round shows up on the scoreboard once it is over, so the next one to
    // appear is the one being played now.
    const roundLength = status.roundTime * 1000;
    const nextRoundIn = start + (status.current_round + 2) * roundLength - now;
    const progress = Math.min(100, Math.max(0, 100 - (nextRoundIn / roundLength) * 100));
    const nextRound =
        nextRoundIn >= 1000
            ? `Next round in ${secondDurationToString(nextRoundIn / 1000)}`
            : "Next round soon...";

    const line = () => {
        if (!started) {
            if (now >= startGrace)
                return <Line left="Game will start soon..." right="Now you can access your VM" />;
            return (
                <Line
                    left="Game has not started!"
                    right={
                        startGrace === start
                            ? `Competition will start at ${formatDate(status.start)}`
                            : `VM access at ${formatDate(status.start_grace)}`
                    }
                />
            );
        }
        if (ended) return <Line left="Game has ended!" right="The game network is locked" />;
        return (
            <Line
                left={status.current_round < 0 ? "Game has started!" : `Current Round: ${status.current_round}`}
                right={status.game_paused ? "Game paused" : nextRound}
            />
        );
    };

    return (
        <Box>
            {line()}
            <Progress
                size="lg"
                value={ended ? 100 : started ? progress : 0}
                color="red"
                animated={!ended && !status.game_paused}
            />
            <Group justify="space-between" mt="sm">
                <Badge size="md" radius="md" color="teal">
                    Starts - {formatDate(status.start)}
                </Badge>
                <Badge size="md" radius="md" color="teal">
                    Ends - {status.end ? formatDate(status.end) : "Will never End"}
                </Badge>
            </Group>
        </Box>
    );
};

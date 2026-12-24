import { useState, useEffect } from 'react';
import { fetchTeams, Team } from '../scripts/net';
import { Accordion, ActionIcon, Box, ScrollAreaAutosize, Text, Title } from '@mantine/core';
import { useApi } from '../scripts/utils';
import { FaArrowRight, FaArrowLeft } from "react-icons/fa";
import { Panel } from './Panel';

const TeamPins = ({ pins }: { pins: Team["pins"] }) => {
    const [index, setIndex] = useState(0);

    if (pins.length === 0) {
        return <Text py="md" ta="center" c="dimmed">This team has no profile yet</Text>;
    }
    const { pin, profile } = pins[index];

    return <Box className='center-flex-col' py={40} style={{ userSelect: "none" }}>
        <small>Profile {profile}</small>
        <Box className='center-flex' style={{ width: "100%", justifyContent: "space-between" }}>
            <ActionIcon variant="subtle" color="gray" size="lg" aria-label="Previous profile"
                disabled={index === 0} onClick={() => setIndex(index - 1)}>
                <FaArrowLeft size={25} />
            </ActionIcon>
            <Title order={1}>{pin}</Title>
            <ActionIcon variant="subtle" color="gray" size="lg" aria-label="Next profile"
                disabled={index === pins.length - 1} onClick={() => setIndex(index + 1)}>
                <FaArrowRight size={25} />
            </ActionIcon>
        </Box>
    </Box>
}

export const AdminDashboard = () => {
    const { token, error, onError } = useApi();
    const [teams, setTeams] = useState<Team[]>([]);

    useEffect(() => {
        fetchTeams(token).then(setTeams).catch(onError);
    }, [token, onError]);

    return <Panel title="Admin Dashboard" error={error}>
        <ScrollAreaAutosize mah="80vh">
            <Accordion>
                {teams.map((team) => (
                    <Accordion.Item key={team.id} value={`team${team.id}`}>
                        <Accordion.Control>{team.name}</Accordion.Control>
                        <Accordion.Panel><TeamPins pins={team.pins} /></Accordion.Panel>
                    </Accordion.Item>
                ))}
            </Accordion>
        </ScrollAreaAutosize>
    </Panel>
}

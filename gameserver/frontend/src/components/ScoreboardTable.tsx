import { Box, Image, Pill, ScrollAreaAutosize, Space, Table, Text, Tooltip } from "@mantine/core";
import { ReactNode, memo } from "react";
import { FaHashtag, FaServer } from "react-icons/fa6";
import { HiOutlineCursorClick } from "react-icons/hi";
import { ImTarget } from "react-icons/im";
import { MdGroups } from "react-icons/md";
import { RiGhostFill } from "react-icons/ri";
import { useNavigate } from "react-router-dom";
import { TeamScores, TeamStatusInfo } from "../scripts/query";
import { useStickyHeader } from "../scripts/utils";
import { DiffArrow } from "./DiffArrow";
import { ServiceScoreData } from "./ServiceScoreData";
import { ServiceWeight } from "./ServiceWeight";

const HEADER_HEIGHT = 60;

type ServiceColumn = { name: string; weight?: number };

const Heading = ({ icon, children }: { icon: ReactNode; children?: ReactNode }) => (
    <Box className="center-flex">
        {icon}
        {children && <Space w="xs" />}
        {children}
    </Box>
);

/** The table shared by the ranking (one row per team, with its logo) and by the
 *  page of a team (one row per round). */
export const ScoreboardTable = ({
    services,
    withLogo,
    children,
}: {
    services: ServiceColumn[];
    withLogo?: boolean;
    children: ReactNode;
}) => {
    const tableRef = useStickyHeader(HEADER_HEIGHT, 60);
    return (
        <ScrollAreaAutosize>
            <Table highlightOnHover striped ref={tableRef}>
                <Table.Thead h={HEADER_HEIGHT} style={{ backgroundColor: "var(--mantine-color-dark-8)" }}>
                    <Table.Tr h={HEADER_HEIGHT}>
                        <Table.Th w={10} px="md">
                            <Heading icon={<FaHashtag size={20} />} />
                        </Table.Th>
                        {withLogo && <Table.Th w={140} />}
                        <Table.Th>
                            <Heading icon={<MdGroups size={26} />}>Team</Heading>
                        </Table.Th>
                        <Table.Th>
                            <Heading icon={<ImTarget size={20} />}>Score</Heading>
                        </Table.Th>
                        {services.map((service) => (
                            <Table.Th key={service.name}>
                                <Heading icon={<FaServer size={20} />}>
                                    {service.name}
                                    <ServiceWeight weight={service.weight} />
                                </Heading>
                            </Table.Th>
                        ))}
                    </Table.Tr>
                </Table.Thead>
                <Table.Tbody>{children}</Table.Tbody>
            </Table>
        </ScrollAreaAutosize>
    );
};

const logoUrl = (image?: string) =>
    image && /^https?:\/\//.test(image)
        ? image
        : `/images/teams/${image || "ctfbox-player.png"}`;

export const ScoreboardRow = memo(
    ({
        label,
        scores,
        team,
        services,
        withLogo,
        to,
    }: {
        /** What the row stands for: a position in the ranking, or a round. */
        label: number;
        scores: TeamScores;
        team?: TeamStatusInfo;
        services: ServiceColumn[];
        withLogo?: boolean;
        /** Where a click on the team goes. */
        to?: string;
    }) => {
        const navigate = useNavigate();
        const link = to
            ? { onClick: () => navigate(to), style: { cursor: "pointer" } }
            : {};

        return (
            <Table.Tr>
                <Table.Td {...link} px="md">
                    <Text ta="center">{label}</Text>
                </Table.Td>
                {withLogo && (
                    <Table.Td {...link}>
                        <Box className="center-flex">
                            <Image src={logoUrl(team?.image)} alt={scores.team} w={120} h={120} />
                        </Box>
                    </Table.Td>
                )}
                <Table.Td>
                    <Box className="center-flex-col">
                        <Text {...link} className="center-flex">
                            {team?.name ?? "Unknown Team"}{" "}
                            {to && <HiOutlineCursorClick size={12} />}
                        </Text>
                        <Space h="3px" />
                        <Pill bg="cyan" c="white" fw="bold" className="center-flex">
                            {scores.team}
                            {team?.nop && (
                                <Tooltip label="NOP team">
                                    <span>
                                        <RiGhostFill style={{ marginBottom: -2, marginLeft: 4 }} />
                                    </span>
                                </Tooltip>
                            )}
                        </Pill>
                    </Box>
                </Table.Td>
                <Table.Td>
                    <Text ta="center" fw="bolder">
                        {scores.score.toFixed(2)}
                    </Text>
                    <DiffArrow diff={scores.services.reduce((sum, service) => sum + service.diff_final_score, 0)} />
                </Table.Td>
                {services.map(({ name }) => (
                    <Table.Td key={name}>
                        <ServiceScoreData score={scores.services.find((score) => score.service === name)} />
                    </Table.Td>
                ))}
            </Table.Tr>
        );
    },
);

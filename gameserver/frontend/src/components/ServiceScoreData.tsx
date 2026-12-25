import { Box, Code, Divider, Space, Text, Tooltip } from "@mantine/core";
import { modals } from "@mantine/modals";
import { ReactNode } from "react";
import { FaSearch, FaShieldAlt, FaStar } from "react-icons/fa";
import { FaCircle, FaGlobe, FaPlug, FaPlus, FaWrench } from "react-icons/fa6";
import { ImTarget } from "react-icons/im";
import { IoSpeedometer } from "react-icons/io5";
import { TeamServiceScore } from "../scripts/query";
import { DiffArrow } from "./DiffArrow";

// Checker status codes, mirroring the constants in gameserver/src/checkers.go.
const CHECK_OK = 101;
// A check that never ran (0 is no round played yet): not a pass, not a failure.
const notRun = (status: number) => status === 0 || status === 100;

const checkColor = (status: number) =>
    notRun(status) ? "gray" : status === CHECK_OK ? "green" : "red";

/** A number with its sign, and nothing in front of a zero. */
const signed = (value: number, digits = 0) =>
    (value > 0 ? "+" : "") + value.toFixed(digits);
const lost = (flags: number) => (flags === 0 ? "0" : `-${flags}`);

const Row = ({ icon, diff, children }: { icon: ReactNode; diff: ReactNode; children: ReactNode }) => (
    <Box display="flex" style={{ alignItems: "center", justifyContent: "space-between", width: "100%" }}>
        <Box display="flex" style={{ alignItems: "center", textWrap: "nowrap" }} pr="xl">
            {icon}
            <Space w="xs" />
            {children}
        </Box>
        {diff}
    </Box>
);

/** One of the three lights of the checker: hover for the message, click for all of it. */
const CheckLight = ({
    name,
    service,
    status,
    message,
    radius,
    children,
}: {
    name: string;
    service: string;
    status: number;
    message: string;
    radius?: string;
    children: ReactNode;
}) => (
    <Tooltip
        label={message ? `${name}: ${message.substring(0, 150)}` : name}
        position="top"
        withArrow
        color={checkColor(status)}
    >
        <Box
            py={4}
            px={10}
            className="center-flex"
            style={{ backgroundColor: checkColor(status), borderRadius: radius, cursor: message ? "pointer" : undefined }}
            onClick={() =>
                message &&
                modals.open({
                    title: `${name} on ${service}`,
                    children: <Code block>{message}</Code>,
                    size: "lg",
                    centered: true,
                })
            }
        >
            {children}
        </Box>
    </Tooltip>
);

export const ServiceScoreData = ({ score }: { score?: TeamServiceScore }) => {
    if (!score) return null;

    const checks = [score.sla_check, score.put_flag, score.get_flag];
    const sla = checks.every(notRun)
        ? "gray"
        : checks.every((status) => status === CHECK_OK || notRun(status))
          ? "green"
          : "red";

    return (
        <>
            <Row icon={<FaGlobe size={16} />} diff={<DiffArrow diff={score.diff_final_score} />}>
                <Text>{score.final_score.toFixed(2)}</Text>
            </Row>
            <Divider my={6} />
            <Row icon={<FaStar size={16} />} diff={<DiffArrow diff={score.diff_score} />}>
                <Text>{score.score.toFixed(2)}</Text>
            </Row>
            <Row
                icon={<ImTarget size={16} />}
                diff={
                    <DiffArrow
                        diff={score.diff_offensive_points}
                        text={`${signed(score.diff_offensive_points, 2)} (${signed(score.diff_stolen_flags)})`}
                    />
                }
            >
                <Text>
                    {signed(score.offensive_points, 2)} ({signed(score.stolen_flags)})
                </Text>
            </Row>
            <Row
                icon={<FaShieldAlt size={16} />}
                diff={
                    <DiffArrow
                        diff={score.diff_defensive_points}
                        text={`${score.diff_defensive_points.toFixed(2)} (${lost(score.diff_lost_flags)})`}
                    />
                }
            >
                <Text>
                    {score.defensive_points.toFixed(2)} ({lost(score.lost_flags)})
                </Text>
            </Row>
            <Row
                icon={<IoSpeedometer size={16} />}
                diff={<DiffArrow diff={Math.round(score.diff_sla * 10000) / 100} />}
            >
                <Text>{(score.sla * 100).toFixed(2)}%</Text>
                <Space w="xs" />
                <Tooltip
                    label={`Rounds up ${score.ticks_up}/${score.ticks_down + score.ticks_up}`}
                    position="top"
                    withArrow
                >
                    <Box>
                        <FaCircle size={16} style={{ color: sla }} />
                    </Box>
                </Tooltip>
            </Row>
            <Row icon={<FaWrench size={16} />} diff={null}>
                <Box p={3} className="center-flex">
                    <CheckLight name="SLA CHECK" service={score.service} status={score.sla_check} message={score.sla_check_msg} radius="6px 0 0 6px">
                        <FaPlug size={14} />
                    </CheckLight>
                    <CheckLight name="PUT FLAG" service={score.service} status={score.put_flag} message={score.put_flag_msg}>
                        <FaPlus size={14} />
                    </CheckLight>
                    <CheckLight name="GET FLAG" service={score.service} status={score.get_flag} message={score.get_flag_msg} radius="0 6px 6px 0">
                        <FaSearch size={14} />
                    </CheckLight>
                </Box>
            </Row>
        </>
    );
};

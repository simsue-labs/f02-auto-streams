// SPDX-License-Identifier: Apache-2.0 OR MIT
pragma solidity ^0.8.27;

import {Test} from "forge-std/Test.sol";
import {Vm} from "forge-std/Vm.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {FilecoinPayV1} from "../src/FilecoinPayV1.sol";
import {MockERC20} from "./mocks/MockERC20.sol";

/// @title Real log generator for the f02 indexer
/// @notice Produces settlement logs from the real FilecoinPayV1 contract, in the shape a
///         chain archive returns them, so `f02/indexer` is calibrated against logs the
///         contract actually emitted rather than against fixtures this repository wrote.
///
///         The contract, the token and the calls are real; the chain *coordinates* are not,
///         because a Foundry test has no chain: `blockNumber` is the harness's block number,
///         and `blockHash` / `transactionHash` are derived deterministically from it so a
///         replay is reproducible. That is stated in the file's first line, and the indexer
///         treats them as opaque keys, so the distinction costs nothing.
///
///         Run from a checkout of FilOzone/filecoin-pay at the pinned commit:
///
///             forge test --match-contract RealLogsTest -vv
///
///         and copy the produced `real_logs.jsonl` into `f02/fixtures/`.
contract RealLogsTest is Test {
    FilecoinPayV1 internal payments;
    MockERC20 internal token;

    address internal payerA = address(0xa11ce00000000000000000000000000000000001);
    address internal payerB = address(0xb0b0000000000000000000000000000000000002);
    address internal payee = address(0xcAFe000000000000000000000000000000000003);
    address internal operator = address(0x0FE2a70000000000000000000000000000000004);
    address internal feeRecipient = address(0xFeE5000000000000000000000000000000000005);

    string[] internal lines;

    function setUp() public {
        vm.roll(1_000);
        payments = new FilecoinPayV1();
        token = new MockERC20("Mock USDFC", "USDFC");
        for (uint256 i = 0; i < 2; i++) {
            address who = i == 0 ? payerA : payerB;
            token.mint(who, 1_000 ether);
            vm.startPrank(who);
            token.approve(address(payments), type(uint256).max);
            payments.deposit(IERC20(address(token)), who, 1_000 ether);
            payments.setOperatorApproval(IERC20(address(token)), operator, true, 1 ether, 1_000 ether, 10_000);
            vm.stopPrank();
        }
    }

    function _rail(address payer, uint256 rate, uint256 lockupPeriod) internal returns (uint256 id) {
        vm.prank(operator);
        id = payments.createRail(IERC20(address(token)), payer, payee, address(0), 500, feeRecipient);
        vm.prank(operator);
        payments.modifyRailLockup(id, lockupPeriod, 0);
        vm.prank(operator);
        payments.modifyRailPayment(id, rate, 0);
    }

    function _sync() internal {
        vm.prank(payerA);
        payments.deposit(IERC20(address(token)), payerA, 0);
        vm.prank(payerB);
        payments.deposit(IERC20(address(token)), payerB, 0);
    }

    /// One JSON object per line, fields exactly as `f02/indexer/events.py` reads them.
    function _recordLogs(uint256 fromIndex) internal {
        Vm.Log[] memory logs = vm.getRecordedLogs();
        for (uint256 i = 0; i < logs.length; i++) {
            Vm.Log memory l = logs[i];
            if (l.emitter != address(payments)) continue;
            // topics as a JSON array of hex strings, data as a single hex string
            string memory topics = "[";
            for (uint256 t = 0; t < l.topics.length; t++) {
                topics = string.concat(topics, t == 0 ? "" : ",", '"', vm.toString(l.topics[t]), '"');
            }
            topics = string.concat(topics, "]");
            string memory blockHash = keccakHex("block", block.number);
            string memory txHash = keccakHex("tx", fromIndex + i);
            lines.push(
                string.concat(
                    '{"address":"',
                    vm.toString(address(payments)),
                    '","topics":',
                    topics,
                    ',"data":"',
                    vm.toString(l.data),
                    '","blockNumber":',
                    vm.toString(block.number),
                    ',"blockHash":"',
                    blockHash,
                    '","transactionHash":"',
                    txHash,
                    '","logIndex":',
                    vm.toString(i),
                    "}"
                )
            );
        }
        vm.recordLogs();
    }

    function keccakHex(string memory tag, uint256 n) internal pure returns (string memory) {
        return string.concat("0x", vm.toString(keccak256(abi.encodePacked(tag, n))));
    }

    function testGenerateRealLogs() public {
        vm.recordLogs();

        // Two payers, two rails: one with a 5 gwei-ish rate, one smaller, so the indexer has
        // more than one stream and a real spread of volumes.
        uint256 railA = _rail(payerA, 0.01 ether, 100);
        uint256 railB = _rail(payerB, 0.004 ether, 60);
        _recordLogs(0);

        // Let both rails accrue, then settle one twice (the second pays zero) and the other
        // once, so replay handling sees a real no-op settlement.
        vm.roll(block.number + 50);
        _sync();
        vm.prank(payerA);
        payments.settleRail(railA, block.number);
        _recordLogs(100);
        vm.prank(payerA);
        payments.settleRail(railA, block.number);
        _recordLogs(200);

        vm.roll(block.number + 30);
        _sync();
        vm.prank(payerB);
        payments.settleRail(railB, block.number);
        _recordLogs(300);

        // Terminate rail B and settle it through the escape hatch after its end epoch: a real
        // terminated-rail settlement, with the finalisation that follows it.
        vm.prank(operator);
        payments.terminateRail(railB);
        _recordLogs(400);
        uint256 endEpoch = payments.getRail(railB).endEpoch;
        vm.roll(endEpoch + 5);
        _sync();
        vm.prank(payerB);
        payments.settleTerminatedRailWithoutValidation(railB);
        _recordLogs(500);

        // A second settlement after finalisation is the case a crank retries; it reverts, so
        // the log set records the successful ones only and the indexer's replay test uses
        // its own duplicates.

        string memory out = "";
        for (uint256 i = 0; i < lines.length; i++) {
            out = string.concat(out, lines[i], "\n");
        }
        vm.writeFile("./real_logs.jsonl", out);
    }
}

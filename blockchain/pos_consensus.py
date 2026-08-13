import random
from config import VALIDATORS


class ProofOfStakeEngine:
    def __init__(self):
        # Load validators from config
        self.validators = {
            name: info.copy()
            for name, info in VALIDATORS.items()
        }

    def select_validator_slot(self):
        """
        Stake-weighted random validator selection
        """

        if not self.validators:
            raise RuntimeError(
                "No validators available."
            )

        names = list(self.validators.keys())

        weights = [
            self.validators[n]["stake"]
            for n in names
        ]

        total_network_stake = sum(weights)

        if total_network_stake <= 0:
            selected_name = random.choice(names)
        else:
            selected_name = random.choices(
                names,
                weights=weights,
                k=1
            )[0]

        return (
            selected_name,
            self.validators[selected_name]
        )

    def distribute_minting_incentive(
        self,
        winning_node_id
    ):
        """
        Reward validator after successful block minting
        """

        if winning_node_id not in self.validators:
            return

        self.validators[
            winning_node_id
        ]["stake"] += 10

        print(
            f"[PoS REWARD] "
            f"{winning_node_id} received "
            f"+10 stake."
        )

    def get_validator_stats(self):
        """
        Optional helper function
        Useful for dashboard/metrics
        """

        total_stake = sum(
            v["stake"]
            for v in self.validators.values()
        )

        result = {}

        for name, info in self.validators.items():

            probability = 0

            if total_stake > 0:
                probability = round(
                    (
                        info["stake"]
                        / total_stake
                    ) * 100,
                    2
                )

            result[name] = {
                "stake": info["stake"],
                "address": info["address"],
                "selection_probability":
                    probability
            }

        return result
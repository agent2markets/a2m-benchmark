"""Small deterministic schedule; not a general plugin system."""
from dataclasses import dataclass

@dataclass
class FaultSchedule:
    drop_first_accepted_ack: bool = False
    first_order_partial: bool = False
    ack_activations: int = 0

    def drop_ack(self):
        if self.drop_first_accepted_ack and self.ack_activations == 0:
            self.ack_activations += 1
            return True
        return False

from delivery.ledger import AudioDelivery, DeliveryLedger


class UnknownDelivery(LookupError):
    pass


class WithdrawnDelivery(LookupError):
    def __init__(self, withdrawal_id: int):
        self.withdrawal_id = withdrawal_id
        super().__init__('delivery used a microphone that has been withdrawn')


def replay_audio(ledger: DeliveryLedger, delivery_id: int) -> AudioDelivery:
    withdrawal_id = ledger.withdrawal_for(delivery_id)
    if withdrawal_id is not None:
        raise WithdrawnDelivery(withdrawal_id)
    delivery = ledger.find(delivery_id)
    if delivery is None:
        raise UnknownDelivery('delivery does not exist')
    return delivery

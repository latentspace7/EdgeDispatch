import unittest

import torch
from training.train import accumulation_group_size, weighted_decision_loss


class DecisionLossTests(unittest.TestCase):
    def test_binary_and_suffix_gradients(self):
        for label in (1, 3):
            logits = (
                torch.arange(35, dtype=torch.float32)
                .reshape(5, 7)
                .div(10)
                .requires_grad_()
            )
            targets = torch.tensor([label, 2, 4, 5, 6])
            actual = weighted_decision_loss(logits, targets, [1, 3], 1.2)
            decision = torch.logsumexp(logits[0, [1, 3]], 0) - logits[0, label]
            suffix = (
                torch.logsumexp(logits[1:], 1) - logits[torch.arange(1, 5), targets[1:]]
            ).mean()
            expected = 1.2 * (decision + 0.1 * suffix)
            self.assertTrue(torch.allclose(actual, expected))
            self.assertTrue(
                torch.allclose(
                    torch.autograd.grad(actual, logits, retain_graph=True)[0],
                    torch.autograd.grad(expected, logits)[0],
                )
            )

    def test_unrelated_first_token_logits_do_not_change_decision_loss(self):
        logits = torch.zeros(5, 7)
        targets = torch.tensor([1, 2, 4, 5, 6])
        before = weighted_decision_loss(logits, targets, [1, 3], 1.0)
        logits[0, 6] = 1000
        self.assertEqual(
            before.item(), weighted_decision_loss(logits, targets, [1, 3], 1.0).item()
        )

    def test_class_weight_scales_entire_objective(self):
        logits = torch.zeros(5, 7)
        targets = torch.tensor([3, 2, 4, 5, 6])
        one = weighted_decision_loss(logits, targets, [1, 3], 1.0)
        two = weighted_decision_loss(logits, targets, [1, 3], 2.0)
        self.assertEqual(two.item(), 2 * one.item())

    def test_final_accumulation_group_uses_twelve_examples(self):
        self.assertEqual(accumulation_group_size(1008, 1020, 16), 16)
        for index in range(1009, 1021):
            self.assertEqual(accumulation_group_size(index, 1020, 16), 12)


if __name__ == "__main__":
    unittest.main()

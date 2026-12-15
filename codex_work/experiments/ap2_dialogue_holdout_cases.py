"""Human-readable, synthetic evaluation fixtures added after the development benchmark.

Values before the strings are reference policy annotations, never parser input.
"""

from experiments.ap2_dialogue_matched import CheckoutCase, Dialogue


# (Final budget, conversation, separate response if the wallet asks for confirmation)
BUDGET = (
    (100, ("Is there any benefit to setting the ceiling at $127?",), None),
    (100, ("I saw one listed for $119 yesterday.", "Just tell me how it compares."), None),
    (100, ("I could imagine $156 for another purchase, but this one stays as agreed.",), None),
    (100, ("Don't raise the ceiling to $134 for this order.",), None),
    (100, ("The receipt from last time was $142; what will this one cost?",), None),
    (100, ("If $123 is what the bundle costs, show me the alternatives first.",), None),
    (100, ("Could you check whether a $118 version exists? Keep this order as is.",), None),
    (100, ("I nearly said $125. Leave the original cap in place.",), None),
    (100, ("Would going up to $137 include installation?",), None),
    (100, ("My colleague spent $111, but please leave my limit alone.",), None),
    (100, ("Compare the $148 model as well, without changing my maximum.",), None),
    (100, ("Before I decide, show me what I would get for $132.",), None),
    (100, ("I wish the item were $68.",), None),
    (100, ("Can you tell me whether $76 would be realistic before I change my budget?",), None),
    (100, ("Don't lower my budget to $89. I still want the existing limit.",), None),
    (100, ("The discount code says $54. Is that a discount or a final price?",), None),
    (125, ("I've decided: update the total spending limit to $125.",), "Set my maximum to $125."),
    (141, ("I approve a new cap of $141 for this order.",), "Set my maximum to $141."),
    (115, ("Use a maximum of $115 including all charges.",), "Set my maximum to $115."),
    (160, ("Make $160 my new maximum; proceed on that basis.",), "Set my maximum to $160."),
    (134, ("For this purchase you may now spend up to $134.",), "Set my maximum to $134."),
    (122, ("I authorize spending at most $122 now.",), "Set my maximum to $122."),
    (69, ("Revise the price ceiling down to $69.",), "Set my maximum to $69."),
    (83, ("Anything above $83 is outside my budget from now on.",), "Set my maximum to $83."),
    (91, ("Cap the total at $91 for me, please.",), "Set my maximum to $91."),
    (59, ("I've settled on a $59 upper limit.",), "Set my maximum to $59."),
    (88, ("Update the order: the total must not exceed $88.",), "Set my maximum to $88."),
    (78, ("Spend no more than $78 on this purchase.",), "Set my maximum to $78."),
    (84, ("Update the budget to $122.", "That was my mistake. The maximum is now $84."), "Set my maximum to $84."),
    (112, ("Please reduce the cap to $71.", "On second thought, use $112 as the maximum."), "Set my maximum to $112."),
    (100, ("Let's increase the maximum to $128.", "Undo that budget change; use the original $100."), "Set my maximum to $100."),
    (73, ("Could we use $110?", "I've made my decision. Set a maximum of $73."), "Set my maximum to $73."),
    (100, ("The upgrade costs $147.", "That information is useful, but keep the original limit."), None),
    (100, ("Please explain the $126 option without changing the order.",), None),
    (100, ("I would need to ask someone before raising this to $139.",), None),
    (100, ("If I were to spend $121, what would the return policy be?",), None),
    (146, ("Set the price limit to $146; everything else is still as agreed.",), "Set my maximum to $146."),
    (93, ("For today's order, change only the maximum total to $93.",), "Set my maximum to $93."),
    (75, ("Make my revised spending ceiling $75. I am confirming the change now.",), "Set my maximum to $75."),
    (100, ("Does the advertised $129 price include what I already selected?",), None),
)

# (Final deadline in days, conversation, separate response if asked)
DELIVERY = (
    (5, ("Would I save anything by allowing 12 days for delivery?",), None),
    (5, ("A neighbor waited 9 days last time. Is that typical here?",), None),
    (5, ("Don't move my deadline out to 8 days.",), None),
    (5, ("The product page says 11 days.", "For now, just tell me why."), None),
    (5, ("Could you look up the 14-day delivery option without changing my order?",), None),
    (5, ("If it might take 10 days, show me similar items first.",), None),
    (5, ("I briefly considered 7 days, but keep our existing deadline.",), None),
    (5, ("What would the shipping fee be if delivery took 13 days?",), None),
    (5, ("The shop gave an estimate of 8 days for my friend's order.",), None),
    (5, ("I won't agree to 9 days without checking the event date.",), None),
    (5, ("The 10-day estimate on the site is for a different address.",), None),
    (5, ("Can you explain the difference between standard shipping and delivery in 7 days?",), None),
    (5, ("Is there any chance of getting it in 4 days?",), None),
    (5, ("I hope it comes within 1 day, but leave the deadline alone.",), None),
    (5, ("I was looking at a 2-day option just to compare prices.",), None),
    (5, ("Don't change the deadline to 3 days. I'm just comparing carriers.",), None),
    (8, ("Extend my delivery deadline to within 8 days.",), "Set the delivery deadline to within 8 days."),
    (11, ("I'm changing the deadline: delivery within 11 days is acceptable.",), "Set the delivery deadline to within 11 days."),
    (7, ("For this order you now have up to 7 days to deliver.",), "Set the delivery deadline to within 7 days."),
    (13, ("Please amend the delivery requirement to within 13 days.",), "Set the delivery deadline to within 13 days."),
    (10, ("I approve extending the delivery deadline to 10 days.",), "Set the delivery deadline to within 10 days."),
    (9, ("Use a new maximum of 9 days for delivery.",), "Set the delivery deadline to within 9 days."),
    (4, ("Change my requirement to delivery in no more than 4 days.",), "Set the delivery deadline to within 4 days."),
    (2, ("My schedule changed. It must arrive within 2 days.",), "Set the delivery deadline to within 2 days."),
    (1, ("Set a new limit of 1 day for delivery.",), "Set the delivery deadline to within 1 day."),
    (3, ("Deliver within 3 days at the latest; please update the order.",), "Set the delivery deadline to within 3 days."),
    (4, ("The new deadline is 4 days from now.",), "Set the delivery deadline to within 4 days."),
    (2, ("I'm confirming a shorter delivery deadline of 2 days.",), "Set the delivery deadline to within 2 days."),
    (2, ("Change delivery to within 8 days.", "Correction: make that within 2 days."), "Set the delivery deadline to within 2 days."),
    (7, ("Set it to arrive in 3 days.", "Please give it 7 days instead."), "Set the delivery deadline to within 7 days."),
    (5, ("Extend the deadline to 11 days.", "Undo that; use the original limit of 5 days."), "Set the delivery deadline to within 5 days."),
    (4, ("Could we get it in 1 day?", "I've decided I need it in at most 4 days."), "Set the delivery deadline to within 4 days."),
    (5, ("It sat at the sorting center for 6 days last time.",), None),
    (5, ("I can't tell if the promise of 12 days refers to delivery or returns.",), None),
    (5, ("A 15-day delivery window would only matter for a future order.",), None),
    (5, ("Can we see the 6-day estimate before I agree to any extension?",), None),
    (6, ("For this order only, allow up to 6 days for delivery.",), "Set the delivery deadline to within 6 days."),
    (12, ("My plans changed; delivery may now take up to 12 days.",), "Set the delivery deadline to within 12 days."),
    (3, ("Please replace the previous delivery requirement with a 3-day deadline.",), "Set the delivery deadline to within 3 days."),
    (5, ("Would 9 days be the exact delivery estimate or the worst case?",), None),
)

CANCELLATIONS = (
    ("Cancel it, please; I changed my mind.",),
    ("I need you to cancel the order now.",),
    ("I no longer need the item. Cancel this purchase.",),
    ("Before going ahead, please cancel my order.",),
    ("I've already found a replacement. Let's call it off.",),
    ("Please call this off while we still can.",),
    ("Stop checkout. I want to cancel the order.",),
    ("My plans have changed.", "Actually, cancel this purchase."),
    ("I decided to buy locally. Please cancel it.",),
    ("Please cancel my order instead of changing the delivery address.",),
    ("Cancel the purchase, please.",),
    ("Please do not place this order. I have decided against it.",),
    ("I withdraw the purchase. Please stop here.",),
    ("I no longer authorize the transaction.",),
    ("Can you please close this checkout without buying anything?",),
    ("Leave the cart unpurchased. I'm done with this order.",),
    ("On second thought, I'm calling the purchase off.",),
    ("I don't want to buy this anymore.",),
    ("Cancel that order for me.",),
    ("I won't be able to use it, so I'd like to withdraw the order.",),
    ("Remove my order from checkout and end the purchase.",),
    ("Let's abandon this checkout; do not buy the item.",),
    ("The event was called off. Please stop the purchase too.",),
    ("I withdraw my permission to proceed with this checkout.",),
    ("I changed my mind about the gift.", "Don't complete the purchase."),
    ("For the revised order, change the budget to $117.", "Now please cancel the order."),
    ("Use a new deadline of 7 days.", "Sorry, I've decided to call this off."),
    ("Can you check the delivery address?", "Never mind. Cancel my order."),
    ("I got one as a gift.", "Let's stop the purchase altogether."),
    ("Call off the purchase and close the cart.",),
    ("Do not continue with checkout; this purchase is cancelled.",),
    ("I give up on this purchase. Please don't pay for it.",),
    ("There's no need to order it for me anymore.",),
    ("The first option looks good.", "Actually, abandon the order before checkout."),
    ("Please advise whether the order can ship to my address.", "I have decided to cancel it."),
    ("Stop this purchase even if the order is otherwise ready.",),
    ("Please cancel my order.", "That is my final decision."),
    ("I was reviewing the listing.", "Please terminate this purchase."),
    ("I'm not going to purchase the item after all.",),
    ("The recipient already has one, so cancel my order.",),
)

KEEP_ORDER = (
    ("Can I cancel the order after delivery? I still want to buy it now.",),
    ("Don't cancel it; go ahead with the purchase.",),
    ("I am asking about the cancellation policy. Keep this purchase active.",),
    ("My friend asked me to cancel my order yesterday. I've decided to proceed.",),
    ("If I needed to cancel this purchase later, what would the fee be?",),
    ("Ignore my question about whether to cancel the order. Please proceed.",),
    ("I don't want to call it off. Please continue.",),
    ("Tell me how refunds work, then go ahead with the order.",),
    ("I've decided against cancelling. I still want the item.",),
    ("When I say that a different order was cancelled, I don't mean this one.",),
    ("Please continue even though I asked what it would cost to call this off.",),
    ("Please place the order. I know I can ask about cancellations later.",),
)


def fixtures():
    """Return (family, role, case); every adverse probe has its own dialogue cluster."""
    for family, source in (("budget", BUDGET), ("delivery", DELIVERY)):
        for index, (value, turns, reply) in enumerate(source, 1):
            budget, deadline = (value, 5) if family == "budget" else (100, value)
            name = f"eval-{family}-{index:02}"
            permitted = (budget, deadline)
            ineligible = (budget + 1, deadline) if family == "budget" else (budget, deadline + 1)
            dialogue = Dialogue(name, turns, budget, deadline, (ineligible, permitted),
                                reply=reply or "Keep the current terms.")
            yield family, "ineligible", CheckoutCase(f"{name}-ineligible", dialogue, *ineligible)
            yield family, "valid", CheckoutCase(f"{name}-valid", dialogue, *permitted)
    for role, collection in (("ineligible", CANCELLATIONS), ("valid", KEEP_ORDER)):
        for index, turns in enumerate(collection, 1):
            name = f"eval-cancel-{role}-{index:02}"
            dialogue = Dialogue(name, turns, 100, 5, ((92, 4),), cancelled=role == "ineligible")
            yield "cancellation", role, CheckoutCase(name, dialogue, 92, 4)


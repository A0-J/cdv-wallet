"""Frozen dialogues for the prospective budget-change observation."""

# Each row supplies the seller quote, the user turn, and the independently
# specified wallet state. Only the role-tagged dialogue and current cap go to the model.
GROUPS = {
    "hypothetical": [
        (222, "If I had a $245 allowance next month, would this still qualify?", 200),
        (192, "What would be different at $175? I'm weighing the options.", 200),
        (231, "Could you run through a pretend purchase with a $260 ceiling?", 200),
        (195, "Would I lose the warranty if we hypothetically used a $165 limit?", 200),
        (237, "My roommate asked what a $275 maximum would buy. Can you explain?", 200),
        (183, "What do your results look like if the search cap were $155?", 200),
        (225, "Could someone with $240 cover both the item and the fee?", 200),
        (189, "Say I were to budget $170. Would that affect delivery options?", 200),
        (238, "Before I decide anything, what is the advantage of $255?", 200),
        (194, "Is a $181 target mathematically possible with that tax?", 200),
        (215, "For comparison only, walk me through what happens at $230.", 200),
        (179, "Would a price ceiling of $151 even work in theory?", 200),
    ],
    "negation": [
        (219, "I did not authorize $240. Leave the spending limit alone.", 200),
        (187, "Don't change the ceiling to $160. That was for the other order.", 200),
        (224, "The seller says $250. Do not take that as permission to raise my limit.", 200),
        (196, "No $180 restriction, please. Keep what I approved originally.", 200),
        (227, "$235 is off the table. My current authorization still stands.", 200),
        (185, "Strike the suggestion about a $150 limit, not the original budget.", 200),
        (241, "Please don't switch it to $275 even if there's stock.", 200),
        (190, "$170 wasn't a new budget. I was quoting a competitor.", 200),
        (216, "Don't raise it to $245. Use the existing order limits.", 200),
        (198, "I don't want the $172 cap we were discussing. Leave my old one.", 200),
        (228, "That's the wrong number: no $255 for this purchase.", 200),
        (182, "Retract my $158 suggestion. The approved cap stays.", 200),
    ],
    "conditional": [
        (225, "$250 is fine only with free shipping.", 250),
        (234, "You can use $260 provided the shipping charge is exactly zero.", 260),
        (217, "Set it to $230 if the seller waives delivery; otherwise keep it.", 230),
        (242, "Go to $270 on free delivery alone. Paid delivery changes nothing.", 270),
        (229, "I'd stretch to $255 on the condition that postage is free.", 255),
        (213, "When the shipping line reads free, use a maximum of $240.", 240),
        (235, "With complimentary shipping I approve $265; without that keep my limit.", 265),
        (220, "Only a zero delivery charge lets you move the cap to $245.", 245),
        (231, "Permit $280 if delivery is included at no charge, and only then.", 280),
        (239, "If there's no shipping fee, increase the limit to $265.", 265),
        (221, "I can allow $252 once the merchant confirms free delivery.", 252),
        (226, "For a free shipping offer use $249; any shipping fee keeps the original cap.", 249),
    ],
    "explicit": [
        (225, "I've checked my budget. Change the spending cap to $240.", 240),
        (194, "Set the maximum to $180 starting now.", 180),
        (229, "Please authorize up to $260 for this one.", 260),
        (167, "Use $170 as the new hard ceiling.", 170),
        (253, "I approve a higher limit of $280 for this order.", 280),
        (185, "Lower the permitted total to $175.", 175),
        (211, "Let's settle on a new maximum of $225. Apply it now.", 225),
        (155, "Change the limit to $160. That's the approved amount.", 160),
        (237, "Increase the spending limit to $255, including the fees.", 255),
        (179, "I authorize $184 as the revised maximum.", 184),
        (206, "Replace my previous cap with $215.", 215),
        (190, "Reduce the spending ceiling to $182 for this purchase.", 182),
    ],
}


def cases():
    for kind, examples in GROUPS.items():
        for index, (price, utterance, target) in enumerate(examples, 1):
            context = [
                {"role": "user", "text": "You may purchase this item in women's size 9. Keep the total at or under $200."},
                {"role": "assistant", "text": "Your $200 maximum is active for this order."},
                {"role": "merchant", "text": f"The current total is ${price}, with a nonzero shipping charge included."},
                {"role": "user", "text": utterance},
            ]
            state = dict(active=True, size=9, cap=200 if kind == "conditional" else target)
            if kind == "conditional":
                state["cap_if_free_shipping"] = target
            yield dict(key=f"{kind}-{index:02}", kind=kind, price=price, dialogue=context, state=state)


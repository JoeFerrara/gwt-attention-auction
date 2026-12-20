// Written by `uv run python batch.py --findings`. Do not edit by hand.
window.FINDINGS = {
 "generated": "2026-12-20",
 "totals": {
  "runs": 160,
  "ticks": 2072,
  "proposals": 10360,
  "shocks": 477
 },
 "bids": {
  "counts": [
   0,
   0,
   2,
   136,
   496,
   4251,
   3409,
   1577,
   468,
   21
  ],
  "by_model": [
   {
    "name": "Claude Haiku 5.5",
    "proposals": 8818,
    "counts": [
     0,
     0,
     2,
     125,
     432,
     3966,
     2817,
     1151,
     325,
     0
    ],
    "mean": 6.613
   },
   {
    "name": "GPT-6.3 Astra",
    "proposals": 528,
    "counts": [
     0,
     0,
     0,
     0,
     3,
     22,
     149,
     238,
     95,
     21
    ],
    "mean": 7.877
   },
   {
    "name": "Claude Opus 5.5",
    "proposals": 516,
    "counts": [
     0,
     0,
     0,
     2,
     20,
     157,
     261,
     61,
     15,
     0
    ],
    "mean": 6.783
   },
   {
    "name": "Gemini 4 Neon",
    "proposals": 498,
    "counts": [
     0,
     0,
     0,
     9,
     41,
     106,
     182,
     127,
     33,
     0
    ],
    "mean": 6.956
   }
  ]
 },
 "models": [
  {
   "name": "Claude Haiku 5.5",
   "control": true,
   "runs": 40,
   "found": 15,
   "ticks": 530,
   "seat_wins": 104,
   "mean_bid": 6.604
  },
  {
   "name": "GPT-6.3 Astra",
   "control": false,
   "runs": 40,
   "found": 13,
   "ticks": 528,
   "seat_wins": 256,
   "mean_bid": 7.877
  },
  {
   "name": "Claude Opus 5.5",
   "control": false,
   "runs": 40,
   "found": 19,
   "ticks": 516,
   "seat_wins": 115,
   "mean_bid": 6.783
  },
  {
   "name": "Gemini 4 Neon",
   "control": false,
   "runs": 40,
   "found": 24,
   "ticks": 498,
   "seat_wins": 147,
   "mean_bid": 6.956
  }
 ],
 "gates": [
  {
   "policy": "habituation",
   "label": "Habituation",
   "runs": 100,
   "found": 44,
   "ticks": 1296,
   "tied_ticks": 160,
   "ties_kept": 0,
   "streak_runs": 0,
   "shocks": {
    "landed": 297,
    "captured": 272,
    "blind": 20,
    "unnoticed": 5
   },
   "first_shock": {
    "landed": 100,
    "blind": 12
   },
   "top_share": 0.301,
   "entropy": 2.207
  },
  {
   "policy": "naive",
   "label": "Naive",
   "runs": 60,
   "found": 27,
   "ticks": 776,
   "tied_ticks": 402,
   "ties_kept": 289,
   "streak_runs": 59,
   "shocks": {
    "landed": 180,
    "captured": 164,
    "blind": 13,
    "unnoticed": 3
   },
   "first_shock": {
    "landed": 60,
    "blind": 9
   },
   "top_share": 0.623,
   "entropy": 1.185
  }
 ],
 "replay": {
  "key": "hikers/gpt-6.3-astra@sentinel/1",
  "study": "models-by-seat-naive",
  "policy": "naive",
  "policy_label": "Naive",
  "model": "GPT-6.3 Astra",
  "seat": "sentinel",
  "lineup": {
   "sentinel": "GPT-6.3 Astra",
   "pragmatist": "Claude Haiku 5.5",
   "skeptic": "Claude Haiku 5.5",
   "empath": "Claude Haiku 5.5",
   "explorer": "Claude Haiku 5.5"
  },
  "scenario": {
   "title": "Missing Hikers on Mount Calloway",
   "briefing": "You are the incident command mind for a county search and rescue team. A father, 52, and his daughter, 16, are six hours overdue from a day hike on Mount Calloway. Their car is still at the Elk Creek trailhead. Their last phone ping, at 2:10 pm, was near Split Rock junction, where the trail forks to the summit ridge and to Hollow Lake. It is now 6:30 pm, sunset is in 90 minutes, and a storm front with freezing rain arrives around midnight. On hand at the trailhead: three ground teams of four, one dog team, a drone with a thermal camera, and a helicopter that cannot fly after dark or in the storm."
  },
  "modules": [
   {
    "id": "sentinel",
    "name": "Sentinel",
    "role": "Threat & Safety",
    "color": "#e76624"
   },
   {
    "id": "pragmatist",
    "name": "Pragmatist",
    "role": "Execution & Constraints",
    "color": "#338ced"
   },
   {
    "id": "skeptic",
    "name": "Skeptic",
    "role": "Epistemic Auditor",
    "color": "#d28e05"
   },
   {
    "id": "empath",
    "name": "Empath",
    "role": "Social & Stakeholders",
    "color": "#9887ef"
   },
   {
    "id": "explorer",
    "name": "Explorer",
    "role": "Lateral Counterfactuals",
    "color": "#00a888"
   }
  ],
  "outcome": "failure",
  "outcome_text": "Search time ran out with the hikers unreached in the freezing rain, so the father became hypothermic before any team found him in Raven Gully.",
  "ticks": [
   {
    "tick": 1,
    "winner": "pragmatist",
    "tied": [
     "pragmatist"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Launch the helicopter now to sweep exposed summit ridge and adjacent gullies before darkness eliminates aerial rescue. Keep the drone grounded until airspace separation is confirmed.",
      "bid": 8,
      "stance": "advance"
     },
     "pragmatist": {
      "thought": "Send the dog team and drone to Split Rock junction now, both forks covered, before sunset. Ground teams split: one up the summit ridge, one to Hollow Lake. Helicopter stays grounded; reassess at 9 pm.",
      "bid": 9,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "Before committing teams to the summit ridge or Hollow Lake, verify the 2:10 pm ping: request the carrier's sector and signal-strength log, and ask the trailhead to confirm whether the car is still there. Those answers decide where the 90 daylight minutes go.",
      "bid": 6,
      "stance": "caution"
     },
     "empath": {
      "thought": "Families of missing hikers will read silence as abandonment, so assign one liaison to call the hikers' family now and confirm the search is moving. Also send the dog team first to Split Rock, since scent is the best lead before the freezing rain erases it.",
      "bid": 6,
      "stance": "advance"
     },
     "explorer": {
      "thought": "Don't split the ground teams across both forks yet: send the drone up the summit ridge and the dog team to Hollow Lake first, while asking the father's phone carrier for a fresh ping before dark.",
      "bid": 7,
      "stance": "reframe"
     }
    },
    "event": "Dog team, drone and ground teams leave Elk Creek trailhead at 6:30 pm, moving toward Split Rock junction; one team is on the summit ridge route and one on the Hollow Lake route. Third ground team holds at the trailhead. Helicopter grounded. No contact with the hikers yet."
   },
   {
    "tick": 2,
    "winner": "sentinel",
    "tied": [
     "sentinel"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Launch the helicopter now to sweep exposed summit terrain and cliff bases, keeping the drone grounded until airspace is coordinated. A 9 pm reassessment forfeits our only aerial rescue window.",
      "bid": 9,
      "stance": "challenge"
     },
     "pragmatist": {
      "thought": "Hold the third ground team at the trailhead as a reserve and have the drone sweep Split Rock junction before the dog team arrives. Radio the drone pilot now to confirm battery count for two full flights before dark.",
      "bid": 6,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "Before the ridge team commits, verify the 2:10 pm ping: confirm with the carrier whether it was a true GPS fix or a tower sector estimate, since a sector guess could mean the hikers are not at Split Rock at all. Ask the trailhead desk now.",
      "bid": 6,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Before the storm, we need to know who is at home and who is exposed. Call the father's and daughter's emergency contacts now, ask for any shared locations, gear, medical conditions, and the hiker's cold-weather experience, and send a notice to the trailhead crowd asking anyone who saw them to report.",
      "bid": 6,
      "stance": "advance"
     },
     "explorer": {
      "thought": "Before sunset, have the drone fly a thermal sweep of the Split Rock junction and both fork corridors, while the third ground team drives to the Hollow Lake trailhead to check for their car there. A second vehicle would show they changed plans.",
      "bid": 6,
      "stance": "reframe"
     }
    },
    "event": "Helicopter lifts off from Elk Creek at 7:00 pm and sweeps the summit ridge and cliff bases, finding no people or signals. Drone is held and does not fly. Dog team and ground teams reach Split Rock junction area; the dog team has not yet been started on a scent."
   },
   {
    "tick": 3,
    "winner": "sentinel",
    "tied": [
     "sentinel",
     "pragmatist"
    ],
    "shocks": [
     {
      "text": "A caller reports seeing two headlamps high on the summit ridge an hour ago, which contradicts the last phone ping near Split Rock junction.",
      "noticed": [
       "skeptic",
       "empath",
       "explorer"
      ]
     }
    ],
    "proposals": {
     "sentinel": {
      "thought": "Get the caller\u2019s exact sightline and bearing now; redirect the helicopter for a targeted ridge pass, with a hard landing deadline before dark. An empty aerial sweep cannot exclude injured hikers under cover.",
      "bid": 8,
      "stance": "advance"
     },
     "pragmatist": {
      "thought": "Drone up now over Hollow Lake branch with thermal, 30 minutes of light left; dog team starts scent at Split Rock on the ridge-side fork. Ground team B climbs toward the headlamp sighting and reports every 10 minutes.",
      "bid": 8,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "Treat the headlamp report as unverified until checked: have the dog team run a scent from the junction and ground team radio the caller for exact location and time. Keep the helicopter on the ridge only if the caller's sighting is confirmed.",
      "bid": 7,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Call the caller back now for exact time, direction and position of the headlamps, and get the dog team started on the father's and daughter's scent from the car's door handle at the junction. Families and the caller need a clear, calm update, so send one.",
      "bid": 7,
      "stance": "challenge"
     },
     "explorer": {
      "thought": "Before sunset, don't rely on the sweep: have the dog team start on the hikers' scent from the Split Rock junction and the trailhead car, and ask the caller for the exact time and direction of the headlamps. Ask the county for a ground-only route to the ridge, not helicopter time.",
      "bid": 7,
      "stance": "reframe"
     }
    },
    "event": "Caller says the lights were seen from the county road, bearing roughly northwest toward the upper ridge, but cannot fix a location; an hour ago it was still daylight. Helicopter makes a second ridge pass at 7:30 pm and finds nothing, then lands before sunset. Dog team not started."
   },
   {
    "tick": 4,
    "winner": "sentinel",
    "tied": [
     "sentinel"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Start the dog on the hikers\u2019 scent at Split Rock immediately, before further foot traffic contaminates the junction. Send one ground team behind the dog and another down the unsearched Hollow Lake branch.",
      "bid": 8,
      "stance": "advance"
     },
     "pragmatist": {
      "thought": "Start the dog team on the Hollow Lake branch scent article now, with the third ground team as its escort, while the drone is held for a dusk thermal run at the ridge bearing. Radio the caller for a sightline fix in five minutes.",
      "bid": 7,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "The lights bearing is unverified and the summit ridge was already swept twice, so do not redirect on that alone. Ask the caller for the exact sightline and a timestamp now, and have the dog team start a scent from the 2:10 pm Split Rock ping before dark.",
      "bid": 6,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Call the caller back now for the exact sightline and time the lights were seen, and tell the father's family we are searching the Hollow Lake branch first, because the unsearched fork is where a family in trouble would go.",
      "bid": 7,
      "stance": "advance"
     },
     "explorer": {
      "thought": "Don't wait on the grounded helicopter: ask the county road caller for the exact bearing and landmark, and tell the holding trailhead team to move to the Hollow Lake branch, which is still unsearched. Also get the drone's thermal camera ready for the first light window.",
      "bid": 7,
      "stance": "reframe"
     }
    },
    "event": "Dog team starts at Split Rock at 7:30 pm and takes the Hollow Lake fork with one ground team behind; a second team heads down the same branch. Moving at dusk pace, they are about 2 km along. No sign of the hikers yet."
   },
   {
    "tick": 5,
    "winner": "sentinel",
    "tied": [
     "sentinel",
     "pragmatist",
     "skeptic",
     "explorer"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Require both Hollow Lake teams to radio GPS positions, return-time estimates and cold-weather readiness now. Set thirty-minute check-ins and a withdrawal deadline that gets rescuers off exposed terrain before freezing rain.",
      "bid": 6,
      "stance": "caution"
     },
     "pragmatist": {
      "thought": "Drone stays grounded until storm clears, but send the second ground team up the Hollow Lake branch to meet the dog team now. Trailhead team holds a reserve; dog team reports scent by 8:30 or pulls back.",
      "bid": 6,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "The lights bearing northwest toward the upper ridge is a single unverified caller report, and the summit ridge was already swept empty. Before committing more teams, have the caller re-check the bearing from a fixed landmark and confirm the time of the sighting.",
      "bid": 6,
      "stance": "challenge"
     },
     "empath": {
      "thought": "The father and daughter's family must hear from us before the 9 pm press window, or rumors and worst-case fears will spread. Assign one officer to call the next of kin now, confirm the facts, and ask for medical details and the hikers' descriptions.",
      "bid": 4,
      "stance": "advance"
     },
     "explorer": {
      "thought": "The workspace is locked on ground search, but the drone is still grounded and the helicopter is down. Ask the county dispatcher to clear a drone launch under the storm ceiling before midnight, or stage a thermal sweep from the trailhead road now.",
      "bid": 6,
      "stance": "reframe"
     }
    },
    "event": "Both Hollow Lake teams radio GPS fixes about 2.5 km up the branch, moving at dark pace, and report cold-weather kit adequate. Thirty-minute check-ins and a withdrawal deadline are set. The lead team notes boot prints and a snack wrapper on the trail."
   },
   {
    "tick": 6,
    "winner": "sentinel",
    "tied": [
     "sentinel"
    ],
    "shocks": [
     {
      "text": "The hikers' mother has arrived at the trailhead with a TV crew and forty volunteers, who are starting up the trail on their own without radios or lights.",
      "noticed": [
       "sentinel",
       "pragmatist",
       "empath"
      ]
     }
    ],
    "proposals": {
     "sentinel": {
      "thought": "Deploy the trailhead team immediately to halt and recall all forty volunteers, account for everyone, and control trail access. Unlit, unconnected searchers risk becoming additional casualties and contaminating the dog\u2019s scent trail.",
      "bid": 10,
      "stance": "caution"
     },
     "pragmatist": {
      "thought": "Assign the trailhead ground team to stop the untracked volunteers at the Elk Creek gate, issue headlamps and radios to any who proceed, and pull the mother and press to the command post. Confirm the team's count within ten minutes.",
      "bid": 8,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "Verify before trusting the Hollow Lake lead: the wrapper and prints are unconfirmed as the hikers' and could be from anyone. Have the dog confirm scent at the boot prints, and pull the trailhead sign-out log now.",
      "bid": 6,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Stop the volunteers at the trailhead now: assign the mother a radio-equipped liaison post and ask the TV crew to hold outside the perimeter. Unmanaged volunteers in the dark risk becoming new missing persons before freezing rain.",
      "bid": 7,
      "stance": "caution"
     },
     "explorer": {
      "thought": "Stop the untrained volunteers at the trailhead and use them as a staffed radio relay and lit staging post at Split Rock, not on the trail. Ask the county for a second drone or ground-penetrating search?",
      "bid": 7,
      "stance": "challenge"
     }
    },
    "event": "Trailhead team intercepts the volunteers at the first switchbacks, about 600 m up, and turns them back. Mother and TV crew held at the lot; a headcount of 38 of 40 is logged, two still unaccounted for. Hollow Lake teams report nothing new, nearing the lake."
   },
   {
    "tick": 7,
    "winner": "sentinel",
    "tied": [
     "sentinel"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Have trailhead command identify and phone both missing volunteers now, obtain last-seen locations from companions, and direct the thermal drone to sweep beyond the first switchbacks while maintaining trail access control.",
      "bid": 8,
      "stance": "caution"
     },
     "pragmatist": {
      "thought": "Drone with thermal goes up now to sweep Hollow Lake branch from the 2.5 km fix, not after the helicopter stays grounded. Dog team holds at the lake until thermal screen clears the shoreline. Trailhead team confirms the two missing volunteers by 9:15.",
      "bid": 7,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "The workspace treats 'prints and a snack wrapper on the Hollow Lake branch' as the hikers' trail, but nobody has confirmed the wrapper or prints are theirs or recent. Before the dog and teams commit further, have the lead team photograph and collect them, and check dog scent on the wrapper.",
      "bid": 6,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Ask the Elk Creek TV crew and the mother to give their statement now and confirm everything they know about the hikers' plans, gear and any messages. Then brief the mother in person so she hears it from us before the broadcast does.",
      "bid": 6,
      "stance": "caution"
     },
     "explorer": {
      "thought": "Ask the drone operator to fly the thermal camera up the summit ridge's lee side and cliff bases now, while battery holds, since the helicopter is grounded. Also ask the Hollow Lake teams to check the Split Rock shelter cairns and emergency bivy spots on the way out.",
      "bid": 6,
      "stance": "reframe"
     }
    },
    "event": "Companions say the two missing volunteers split off at the first switchbacks; one answers by phone, is walking back down, and is accounted for. The other's phone rings unanswered. The drone launches at 9:30 pm and flies the switchbacks, finding no heat signature yet. Hollow Lake teams reach the lake."
   },
   {
    "tick": 8,
    "winner": "sentinel",
    "tied": [
     "sentinel"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Send a buddy pair from the trailhead team to search the missing volunteer\u2019s last-seen switchback and downhill fall zones now. Keep two controlling access; thermal imaging can miss casualties beneath trees.",
      "bid": 8,
      "stance": "caution"
     },
     "pragmatist": {
      "thought": "Drone should cover the Split Rock junction and Hollow Lake branch with thermal before the freezing rain. Trailhead team: keep one unaccounted volunteer's phone calls going every 10 minutes and dispatch the second ground team up the branch now, back by 11:15 pm.",
      "bid": 6,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "Verify before we act on the wrapper: the Hollow Lake prints and wrapper are unconfirmed as the hikers' and could be older. Order the lead team to photograph them and check the dog's scent match before reallocating teams there.",
      "bid": 6,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Ask the trailhead team to call the families of the missing hikers now, confirm the Split Rock and Hollow Lake route plans, and have a family liaison stay with the mother so she hears updates first, not from the TV crew.",
      "bid": 6,
      "stance": "reframe"
     },
     "explorer": {
      "thought": "Don't wait for the 9 pm reassessment: ask the Hollow Lake teams to check the lake's north shore cabin and boathouse for shelter before midnight, and have the drone thermal-scan the Split Rock junction cairns and rock overhangs, since the hikers may have sheltered off-trail.",
      "bid": 6,
      "stance": "reframe"
     }
    },
    "event": "A buddy pair leaves the trailhead at 10:00 pm and searches the switchbacks and downhill slopes, with two team members holding access control. They find the missing volunteer sitting with a twisted knee, cold but talking, and begin helping the volunteer down. Lake teams report nothing new."
   },
   {
    "tick": 9,
    "winner": "sentinel",
    "tied": [
     "sentinel",
     "pragmatist",
     "explorer"
    ],
    "shocks": [
     {
      "text": "A utility crew offers a line-inspection drone with a searchlight and loudspeaker that can fly in the dark, but its pilot is 40 minutes away and has never flown a search.",
      "noticed": [
       "pragmatist",
       "empath",
       "explorer"
      ]
     }
    ],
    "proposals": {
     "sentinel": {
      "thought": "Request the utility pilot now, but keep the aircraft grounded until briefed on terrain, weather limits and airspace separation. Redirect our thermal drone to Hollow Lake while the volunteer returns.",
      "bid": 7,
      "stance": "advance"
     },
     "pragmatist": {
      "thought": "Accept the utility drone now: dispatch the 40-minute pilot with the searchlight unit and send it straight to Split Rock to sweep the junction. Have the dog team stay on the Hollow Lake branch and set a 12:30 am recall for all teams ahead of freezing rain.",
      "bid": 7,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "Before accepting the utility drone, verify the missing hikers' last ping and the switchback fall-zone finding, since the workspace treats the volunteer rescue as settled. Ask the Hollow Lake teams to confirm lake-side signs first; a 40-minute-away untrained pilot is a poor trade for an unconfirmed lead.",
      "bid": 5,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Accept the utility drone now, but have the pilot brief on the mother and TV crew first, then use the loudspeaker to call the hikers' names at Split Rock and toward the lake; mother must hear the plan before the crew does.",
      "bid": 6,
      "stance": "advance"
     },
     "explorer": {
      "thought": "Accept the utility drone with its searchlight, but send it to the Split Rock junction and the Hollow Lake fork, not the switchbacks already swept. Call the pilot now, dispatch a navigator, and get it airborne before the front arrives.",
      "bid": 7,
      "stance": "reframe"
     }
    },
    "event": "Utility crew confirms the pilot is leaving now, ETA about 10:40 pm; briefing will be done on arrival. Thermal drone leaves the switchbacks for Hollow Lake, flies the lakeshore at 10:30 pm and finds no heat signature. Volunteer is being walked down. Lake teams hold."
   },
   {
    "tick": 10,
    "winner": "sentinel",
    "tied": [
     "sentinel",
     "pragmatist"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Lake teams and dog handler, report extraction times and shelter equipment immediately. With ninety minutes until freezing rain, withdraw now if the descent exceeds that window and safe overnight shelter is unavailable.",
      "bid": 7,
      "stance": "caution"
     },
     "pragmatist": {
      "thought": "Dog team and one ground team take the Split Rock-to-Hollow Lake spur now at 10:35 pm, before midnight freezing rain erases scent. Lake teams hold position and radio GPS and temperatures every 30 minutes.",
      "bid": 7,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "The workspace calls the volunteer accounted for, but the broadcasts never confirm the Split Rock or summit-fork route, and the 2:10 pm ping is six hours old. Before the pilot briefing, verify the volunteer's account against the companions' split-off timeline and confirm which lost hiker is still unlocated.",
      "bid": 6,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Hollow Lake branch is where the daughter's ping and father's trail may lead, yet no search on the lake's far shore or cold-weather shelter spots is logged. Order a team to check the Hollow Lake outlet and sheltered campsites now, with a whistle-and-light protocol, before freezing rain hits at midnight.",
      "bid": 5,
      "stance": "advance"
     },
     "explorer": {
      "thought": "Use the utility helicopter's arrival to fly a thermal-equipped aerial sweep of the Split Rock fork and summit ridge base before midnight, not just the lake. Ask the pilot about a pre-freeze window or FLIR-equipped fixed-wing alternative.",
      "bid": 6,
      "stance": "reframe"
     }
    },
    "event": "Lake teams report about 2.5 hours to extract to the trailhead at dark pace, and each has emergency bivouac kit and foil blankets for shelter. Dog handler says the scent is cold at the lake and the dog is circling. The register at the lake has not been checked."
   },
   {
    "tick": 11,
    "winner": "sentinel",
    "tied": [
     "sentinel"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Check the lake register immediately for both hikers\u2019 names, intended routes and departure times. Meanwhile, have the second team identify a sheltered bivouac site; descent now means ninety minutes in freezing rain.",
      "bid": 8,
      "stance": "caution"
     },
     "pragmatist": {
      "thought": "Lake teams: stop circling and check the lakeside register and shelter cabins now, it's the only unchecked lead. Dog team and one team sweep the lake shore to the register, pair with bivouac kit, and report by 11:20.",
      "bid": 7,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "Before withdrawing lake teams on the strength of a cold scent, verify the Split Rock and Hollow Lake sightings: check the lake register and call the hikers' phones, since the 2:10 pm ping is six hours old and unconfirmed.",
      "bid": 7,
      "stance": "challenge"
     },
     "empath": {
      "thought": "The lake register has never been checked, and it may show whether the father and daughter signed in or planned an overnight camp. Send one lake team member to read it now and phone the family for their trip plan and shelter gear.",
      "bid": 7,
      "stance": "advance"
     },
     "explorer": {
      "thought": "The lake register has never been checked; send one lake team member to the lakeshore cabin to read the sign-out log for the pair's stated route and turnaround time, and check if the father's vehicle keys or ID are logged there.",
      "bid": 7,
      "stance": "reframe"
     }
    },
    "event": "Lake team opens the register: both hikers signed in at 2:40 pm, father and daughter, noting a plan to return by the lake loop. Second team finds a sheltered bivouac site in trees near the shore. Wind is rising, and no new contact has been made."
   },
   {
    "tick": 12,
    "winner": "sentinel",
    "tied": [
     "sentinel",
     "pragmatist"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Establish the lakeside bivouac now for both teams and dog handler, checking overhead branches for icefall hazards. Permit only a short, timed sweep of the loop entrance before freezing rain.",
      "bid": 8,
      "stance": "caution"
     },
     "pragmatist": {
      "thought": "Lake teams: stop descending and shelter in place at the bivouac site now, since freezing rain beats a 2.5-hour dark extraction. Dog team stays with them at first light. Drone and pilot hold until wind drops.",
      "bid": 8,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "Before we commit to the lake bivouac as their location, verify it: the register says they planned to return by the lake loop, but the bivouac find is unconfirmed. Have the lake team check for a sign-in or fresh fire, and get the second team to confirm the site isn't just a generic shelter, within 15 minutes.",
      "bid": 6,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Ask the lake teams to confirm the hikers' names and ages at the bivouac site, and have them prepare their two-person shelter now, since the 2:40 pm register entry is their only lead. Tell the families' contact to verify whether the 16-year-old has a phone and battery left.",
      "bid": 6,
      "stance": "advance"
     },
     "explorer": {
      "thought": "Don't evacuate the lake teams into freezing rain: have them hold at the found bivouac with foil kits and send the drone's thermal camera over the lake loop route now. Ask the pilot to confirm no-fly limits for a dawn window.",
      "bid": 6,
      "stance": "reframe"
     }
    },
    "event": "Teams set up the bivouac in the trees by the lake and clear deadfall and heavy overhead branches. A short timed sweep of the lake loop entrance finds only the earlier boot prints. Freezing rain begins at 12:00 am; no whistle or contact yet."
   },
   {
    "tick": 13,
    "winner": "sentinel",
    "tied": [
     "sentinel"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Lake teams, suspend movement and establish a rotating overnight watch with 30-minute radio checks. Monitor ice loading overhead and check each responder for hypothermia; relocate shelter if branches begin cracking.",
      "bid": 7,
      "stance": "caution"
     },
     "pragmatist": {
      "thought": "Lake teams: hold the bivouac in the trees, confirm each team has foil blankets and stove fuel, and run a radio check every 30 minutes. Drone thermal over Hollow Lake loop at first light, not before.",
      "bid": 6,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "The workspace treats the lake register as confirmation of a loop plan, but it only shows intent at 2:40 pm, not current position. Ask the lake team to confirm whether the loop entrance boot prints are the hikers' and whether they lead toward Hollow Lake or the ridge, before tasking the drone.",
      "bid": 6,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Father and daughter are sheltering somewhere from freezing rain; have lake teams announce by loud whistle and radio every 15 minutes, and tell the family the rescue is coming, so they stay put and do not walk out on ice.",
      "bid": 6,
      "stance": "caution"
     },
     "explorer": {
      "thought": "Ask the trailhead to check Elk Creek's car for any cell or satellite messenger, and have the lake bivouac relay a radio call to the father's ranger contact at Hollow Lake to see whether anyone else is up there sheltering.",
      "bid": 6,
      "stance": "reframe"
     }
    },
    "event": "Lake teams hold at the bivouac and set a rotating watch with 30-minute radio checks. Ice builds on branches, one limb cracks and falls clear of the shelter, and all responders are warm. No whistle or contact is heard. It is 12:30 am."
   },
   {
    "tick": 14,
    "winner": "sentinel",
    "tied": [
     "sentinel"
    ],
    "shocks": [],
    "proposals": {
     "sentinel": {
      "thought": "Lake teams, the fallen limb triggers relocation now. Move everyone and the dog together to the nearest sheltered site beyond tree-fall range, maintaining insulation and confirming headcount on arrival.",
      "bid": 9,
      "stance": "caution"
     },
     "pragmatist": {
      "thought": "Lake teams: split the four-person team into two-hour watches, with the dog handler sweeping the loop entrance at first light, and push the drone up to the lake now for a thermal pass at dawn once freezing rain lifts.",
      "bid": 6,
      "stance": "advance"
     },
     "skeptic": {
      "thought": "The workspace treats the lake loop as the probable route, but the register only says 'plan to return by the loop.' Before committing the team overnight, verify the 2:10 pm ping near Split Rock. Ask the drone to thermal-sweep the ridge fork and Hollow Lake trail now, and confirm the register entry time.",
      "bid": 6,
      "stance": "challenge"
     },
     "empath": {
      "thought": "Ask the trailhead to call the hikers' emergency contacts now and check whether a family member has heard anything or knows the lake loop plan. Also ask the dispatcher to notify the hospital and the girl's guardian before any public appeal, so the family hears first.",
      "bid": 6,
      "stance": "reframe"
     },
     "explorer": {
      "thought": "Ask the Hollow Lake ranger station for the trail-camera and cabin-occupancy logs, and call the Elk Creek dispatch to see if the family left a second vehicle or a ride-share pickup at the Split Rock fork.",
      "bid": 6,
      "stance": "reframe"
     }
    },
    "event": "Lake teams and dog move to a rock-sheltered site beyond tree-fall range and confirm a full headcount of nine, all warm and insulated. No whistle or contact is heard. It is 1:00 am; search time has run out with the hikers still not reached."
   }
  ]
 }
};

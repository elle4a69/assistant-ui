"""
Builder for AI_Booking_Relay.shortcut and AI_Booking_Relay.plist
Complies with Frank's unified iOS Shortcut specification:
1. Single Import Question: "Enter your Booking System Client Token:"
2. Device Health & Battery Telemetry:
   - Fetches Battery Level (getbatterylevel) - 100% universal across all iOS versions with zero permissions required.
   - Zero Location Services prompts, zero Wi-Fi queries, zero "Unknown Action" errors.
   - Bundles battery telemetry into /webhook/log and /webhook/inbound payloads.
3. Native Apple Calendar Event Creation on Device:
   - If outbound response contains 'calendar_event', executes is.workflow.actions.addnewevent
     with ShowWhenRun: False to write directly into the native iOS Apple Calendar.
4. Inbound/Outbound Smart Branching:
   - Outbound Mode: Doorbell SMS from Gateway (+61432172148 / 432172148), SYNC_AI, DOORBELL, or manual tap.
   - Inbound Mode: Customer SMS -> forwards to /webhook/inbound.
5. Reliability & Hardening:
   - Show When Run: False across all messaging and calendar actions.
   - Clean CustomOutputNames and validated UUID attachments.
   - Completely stripped of location checks and deprecated actions to ensure rock-solid, silent background execution.
"""

import copy
import os
import plistlib
import shutil
import uuid

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
BASE_PLIST_PATH = os.path.join(REPO_ROOT, "AI_Booking_Relay_Master.plist")
UNIFIED_PLIST_PATH = os.path.join(REPO_ROOT, "AI_Booking_Relay.plist")
UNIFIED_SHORTCUT_PATH = os.path.join(REPO_ROOT, "AI_Booking_Relay.shortcut")


def build_unified_relay_workflow():
    with open(BASE_PLIST_PATH, "rb") as f:
        base_workflow = plistlib.load(f)

    # Clean top-level workflow dictionary
    workflow = copy.deepcopy(base_workflow)
    workflow["WFWorkflowClientVersion"] = "2605.0.5"
    workflow["WFWorkflowHasShortcutInputVariables"] = True
    workflow["WFWorkflowIcon"] = {
        "WFWorkflowIconGlyphNumber": 59795,  # Message icon
        "WFWorkflowIconStartColor": 431817727,
    }

    # 1. Single Import Question
    workflow["WFWorkflowImportQuestions"] = [
        {
            "ActionIndex": 0,
            "Category": "Parameter",
            "DefaultValue": "CLIENT_01",
            "ParameterKey": "WFTextActionText",
            "Text": "Enter your Booking System Client Token:",
        }
    ]

    actions = []

    # Action 0: Token Text block
    act0_uuid = str(uuid.uuid4()).upper()
    act0 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.gettext",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Token Text",
            "UUID": act0_uuid,
            "WFTextActionText": "CLIENT_01",
        },
    }
    actions.append(act0)

    # Action 1: Set Variable Tenant Token
    act1 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.setvariable",
        "WFWorkflowActionParameters": {
            "WFInput": {
                "Value": {
                    "OutputName": "Token Text",
                    "OutputUUID": act0_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
            "WFVariableName": "Tenant Token",
        },
    }
    actions.append(act1)

    # Action 2: Get Battery Level (universal across iOS 14-18+, zero permissions)
    act2_uuid = str(uuid.uuid4()).upper()
    act2 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getbatterylevel",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Battery Level",
            "UUID": act2_uuid,
        },
    }
    actions.append(act2)

    # Action 3: Text block: Trigger Details (Sender & Content from Shortcut Input)
    act3_uuid = str(uuid.uuid4()).upper()
    act3 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.gettext",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Trigger Details",
            "UUID": act3_uuid,
            "WFTextActionText": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "Aggrandizements": [
                                {
                                    "PropertyName": "Sender",
                                    "Type": "WFPropertyVariableAggrandizement",
                                }
                            ],
                            "Type": "ExtensionInput",
                        },
                        "{2, 1}": {
                            "Aggrandizements": [
                                {
                                    "PropertyName": "Content",
                                    "Type": "WFPropertyVariableAggrandizement",
                                }
                            ],
                            "Type": "ExtensionInput",
                        },
                    },
                    "string": "\ufffc \ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
        },
    }
    actions.append(act3)

    # --- STANDARD INBOUND / OUTBOUND BRANCHING ---
    # Action 10: Text Match: Match Gateway sender, trigger keywords, or empty manual tap
    act10_uuid = str(uuid.uuid4()).upper()
    act10 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.text.match",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Trigger Matches",
            "UUID": act10_uuid,
            "WFMatchTextCaseSensitive": False,
            "WFMatchTextPattern": r"432172148|SYNC_AI|DOORBELL|^\s*$",
            "text": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "Trigger Details",
                            "OutputUUID": act3_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
        },
    }
    actions.append(act10)

    group_branch = str(uuid.uuid4()).upper()

    # Action 11: If Trigger Matches has any value -> True Branch (Outbound Mode)
    act11 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_branch,
            "WFCondition": 100,
            "WFControlFlowMode": 0,
            "WFInput": {
                "Type": "Variable",
                "Variable": {
                    "Value": {
                        "OutputName": "Trigger Matches",
                        "OutputUUID": act10_uuid,
                        "Type": "ActionOutput",
                    },
                    "WFSerializationType": "WFTextTokenAttachment",
                },
            },
        },
    }
    actions.append(act11)

    # --- TRUE BRANCH: OUTBOUND MODE ---

    # Action 12: POST /webhook/log (Doorbell wake-up log with battery telemetry)
    act12_uuid = str(uuid.uuid4()).upper()
    act12 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Wakeup Telemetry Response",
            "UUID": act12_uuid,
            "WFHTTPMethod": "POST",
            "WFJSONValues": {
                "Value": {
                    "WFDictionaryFieldValueItems": [
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "event"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {"string": "DOORBELL_WOKE_UP"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "token"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "Type": "Variable",
                                            "VariableName": "Tenant Token",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "source"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {"string": "ios_shortcut"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "battery_level"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "OutputName": "Battery Level",
                                            "OutputUUID": act2_uuid,
                                            "Type": "ActionOutput",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                    ]
                },
                "WFSerializationType": "WFDictionaryFieldValue",
            },
            "WFURL": "https://assistant-ui-hub.fly.dev/webhook/log",
        },
    }
    actions.append(act12)

    # Action 13: GET /webhook/outbound?token=
    url_prefix = "https://assistant-ui-hub.fly.dev/webhook/outbound?token="
    range_key = f"{{{len(url_prefix)}, 1}}"
    act13_uuid = str(uuid.uuid4()).upper()
    act13 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Outbound Response",
            "ShowHeaders": False,
            "UUID": act13_uuid,
            "WFHTTPMethod": "GET",
            "WFURL": {
                "Value": {
                    "attachmentsByRange": {
                        range_key: {
                            "Type": "Variable",
                            "VariableName": "Tenant Token",
                        }
                    },
                    "string": f"{url_prefix}\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
        },
    }
    actions.append(act13)

    # Action 14: Detect Dictionary from Output of Action 13
    act14_uuid = str(uuid.uuid4()).upper()
    act14 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.detect.dictionary",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Outbound JSON Dictionary",
            "UUID": act14_uuid,
            "WFInput": {
                "Value": {
                    "OutputName": "Outbound Response",
                    "OutputUUID": act13_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act14)

    # Action 15: Get Value for Key "has_message"
    act15_uuid = str(uuid.uuid4()).upper()
    act15 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Has Message",
            "UUID": act15_uuid,
            "WFDictionaryKey": "has_message",
            "WFInput": {
                "Value": {
                    "OutputName": "Outbound JSON Dictionary",
                    "OutputUUID": act14_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act15)

    # Action 16: Conditional: If Has Message is "yes"
    group_has_msg = str(uuid.uuid4()).upper()
    act16 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_has_msg,
            "WFCondition": 4,
            "WFConditionalActionString": "yes",
            "WFControlFlowMode": 0,
            "WFInput": {
                "Type": "Variable",
                "Variable": {
                    "Value": {
                        "Aggrandizements": [
                            {
                                "CoercionItemClass": "WFStringContentItem",
                                "Type": "WFCoercionVariableAggrandizement",
                            }
                        ],
                        "OutputName": "Has Message",
                        "OutputUUID": act15_uuid,
                        "Type": "ActionOutput",
                    },
                    "WFSerializationType": "WFTextTokenAttachment",
                },
            },
        },
    }
    actions.append(act16)

    # Action 17: Get Value for Key "messages"
    act17_uuid = str(uuid.uuid4()).upper()
    act17 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Message Batch List",
            "UUID": act17_uuid,
            "WFDictionaryKey": "messages",
            "WFInput": {
                "Value": {
                    "OutputName": "Outbound JSON Dictionary",
                    "OutputUUID": act14_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act17)

    # Action 18: Repeat with Each in Message Batch List
    group_repeat = str(uuid.uuid4()).upper()
    act18 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.repeat.each",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_repeat,
            "WFControlFlowMode": 0,
            "WFInput": {
                "Value": {
                    "OutputName": "Message Batch List",
                    "OutputUUID": act17_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act18)

    # Action 19: Get recipient phone
    act19_uuid = str(uuid.uuid4()).upper()
    act19 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Customer Phone",
            "UUID": act19_uuid,
            "WFDictionaryKey": "recipient",
            "WFInput": {
                "Value": {
                    "Type": "RepeatItem",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act19)

    # Action 20: Get message body
    act20_uuid = str(uuid.uuid4()).upper()
    act20 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "AI Reply",
            "UUID": act20_uuid,
            "WFDictionaryKey": "body",
            "WFInput": {
                "Value": {
                    "Type": "RepeatItem",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act20)

    # Action 21: Get image_url
    act21_uuid = str(uuid.uuid4()).upper()
    act21 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Image URL",
            "UUID": act21_uuid,
            "WFDictionaryKey": "image_url",
            "WFInput": {
                "Value": {
                    "Type": "RepeatItem",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act21)

    # Action 22: Get message_id
    act22_uuid = str(uuid.uuid4()).upper()
    act22 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Message ID",
            "UUID": act22_uuid,
            "WFDictionaryKey": "message_id",
            "WFInput": {
                "Value": {
                    "Type": "RepeatItem",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act22)

    # --- NATIVE APPLE CALENDAR DISPATCH ---
    # Action 23: Get calendar_event dictionary from message
    act23_uuid = str(uuid.uuid4()).upper()
    act23 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Calendar Event",
            "UUID": act23_uuid,
            "WFDictionaryKey": "calendar_event",
            "WFInput": {
                "Value": {
                    "Type": "RepeatItem",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act23)

    group_cal = str(uuid.uuid4()).upper()

    # Action 24: If Calendar Event has any value
    act24 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_cal,
            "WFCondition": 100,
            "WFControlFlowMode": 0,
            "WFInput": {
                "Type": "Variable",
                "Variable": {
                    "Value": {
                        "OutputName": "Calendar Event",
                        "OutputUUID": act23_uuid,
                        "Type": "ActionOutput",
                    },
                    "WFSerializationType": "WFTextTokenAttachment",
                },
            },
        },
    }
    actions.append(act24)

    # Action 25: Get calendar title
    act25_uuid = str(uuid.uuid4()).upper()
    act25 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Event Title",
            "UUID": act25_uuid,
            "WFDictionaryKey": "title",
            "WFInput": {
                "Value": {
                    "OutputName": "Calendar Event",
                    "OutputUUID": act23_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act25)

    # Action 26: Get calendar start_date
    act26_uuid = str(uuid.uuid4()).upper()
    act26 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Event Start",
            "UUID": act26_uuid,
            "WFDictionaryKey": "start_date",
            "WFInput": {
                "Value": {
                    "OutputName": "Calendar Event",
                    "OutputUUID": act23_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act26)

    # Action 27: Get calendar end_date
    act27_uuid = str(uuid.uuid4()).upper()
    act27 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Event End",
            "UUID": act27_uuid,
            "WFDictionaryKey": "end_date",
            "WFInput": {
                "Value": {
                    "OutputName": "Calendar Event",
                    "OutputUUID": act23_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act27)

    # Action 28: Get calendar location
    act28_uuid = str(uuid.uuid4()).upper()
    act28 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Event Location",
            "UUID": act28_uuid,
            "WFDictionaryKey": "location",
            "WFInput": {
                "Value": {
                    "OutputName": "Calendar Event",
                    "OutputUUID": act23_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act28)

    # Action 29: Get calendar notes
    act29_uuid = str(uuid.uuid4()).upper()
    act29 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Event Notes",
            "UUID": act29_uuid,
            "WFDictionaryKey": "notes",
            "WFInput": {
                "Value": {
                    "OutputName": "Calendar Event",
                    "OutputUUID": act23_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
        },
    }
    actions.append(act29)

    # Action 30: Add New Calendar Event (ShowWhenRun: False)
    act30_uuid = str(uuid.uuid4()).upper()
    act30 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.addnewevent",
        "WFWorkflowActionParameters": {
            "ShowWhenRun": False,
            "UUID": act30_uuid,
            "WFCalendarItemTitle": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "Event Title",
                            "OutputUUID": act25_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
            "WFCalendarItemStartDate": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "Event Start",
                            "OutputUUID": act26_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
            "WFCalendarItemEndDate": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "Event End",
                            "OutputUUID": act27_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
            "WFCalendarItemLocation": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "Event Location",
                            "OutputUUID": act28_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
            "WFCalendarItemNotes": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "Event Notes",
                            "OutputUUID": act29_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
        },
    }
    actions.append(act30)

    # Action 31: End If (Calendar event check)
    act31 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_cal,
            "WFControlFlowMode": 2,
        },
    }
    actions.append(act31)

    # --- MESSAGE DISPATCH (MMS or SMS) ---
    # Action 32: If Image URL has any value (MMS vs SMS)
    group_media = str(uuid.uuid4()).upper()
    act32 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_media,
            "WFCondition": 100,
            "WFControlFlowMode": 0,
            "WFInput": {
                "Type": "Variable",
                "Variable": {
                    "Value": {
                        "Aggrandizements": [
                            {
                                "CoercionItemClass": "WFURLContentItem",
                                "Type": "WFCoercionVariableAggrandizement",
                            }
                        ],
                        "OutputName": "Image URL",
                        "OutputUUID": act21_uuid,
                        "Type": "ActionOutput",
                    },
                    "WFSerializationType": "WFTextTokenAttachment",
                },
            },
        },
    }
    actions.append(act32)

    # Action 33: Download Media URL
    act33_uuid = str(uuid.uuid4()).upper()
    act33 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Downloaded Media",
            "UUID": act33_uuid,
            "WFHTTPMethod": "GET",
            "WFURL": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "Image URL",
                            "OutputUUID": act21_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
        },
    }
    actions.append(act33)

    # Action 34: Send Message (MMS) with ShowWhenRun: False
    act34_uuid = str(uuid.uuid4()).upper()
    act34 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.sendmessage",
        "WFWorkflowActionParameters": {
            "IntentSlug": "sirikit.intents.custom.SendMessageIntent",
            "ShowWhenRun": False,
            "UUID": act34_uuid,
            "WFSendMessageActionAttachments": {
                "Value": {
                    "OutputName": "Downloaded Media",
                    "OutputUUID": act33_uuid,
                    "Type": "ActionOutput",
                },
                "WFSerializationType": "WFTextTokenAttachment",
            },
            "WFSendMessageActionRecipients": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "Customer Phone",
                            "OutputUUID": act19_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
            "WFSendMessageActionText": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "AI Reply",
                            "OutputUUID": act20_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
        },
    }
    actions.append(act34)

    # Action 35: Conditional: Otherwise (SMS)
    act35 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_media,
            "WFControlFlowMode": 1,
        },
    }
    actions.append(act35)

    # Action 36: Send Message (SMS) with ShowWhenRun: False
    act36_uuid = str(uuid.uuid4()).upper()
    act36 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.sendmessage",
        "WFWorkflowActionParameters": {
            "IntentSlug": "sirikit.intents.custom.SendMessageIntent",
            "ShowWhenRun": False,
            "UUID": act36_uuid,
            "WFSendMessageActionRecipients": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "Customer Phone",
                            "OutputUUID": act19_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
            "WFSendMessageActionText": {
                "Value": {
                    "attachmentsByRange": {
                        "{0, 1}": {
                            "OutputName": "AI Reply",
                            "OutputUUID": act20_uuid,
                            "Type": "ActionOutput",
                        }
                    },
                    "string": "\ufffc",
                },
                "WFSerializationType": "WFTextTokenString",
            },
        },
    }
    actions.append(act36)

    # Action 37: End If (media)
    act37 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_media,
            "WFControlFlowMode": 2,
        },
    }
    actions.append(act37)

    # Action 38: POST /webhook/sent (Sent delivery receipt)
    act38_uuid = str(uuid.uuid4()).upper()
    act38 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Delivery Ack Response",
            "UUID": act38_uuid,
            "WFHTTPMethod": "POST",
            "WFJSONValues": {
                "Value": {
                    "WFDictionaryFieldValueItems": [
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "token"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "Type": "Variable",
                                            "VariableName": "Tenant Token",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "message_id"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "OutputName": "Message ID",
                                            "OutputUUID": act22_uuid,
                                            "Type": "ActionOutput",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "status"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {"string": "SENT_HANDOFF"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                    ]
                },
                "WFSerializationType": "WFDictionaryFieldValue",
            },
            "WFURL": "https://assistant-ui-hub.fly.dev/webhook/sent",
        },
    }
    actions.append(act38)

    # Action 39: POST /webhook/log (Sent telemetry with battery)
    act39_uuid = str(uuid.uuid4()).upper()
    act39 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Telemetry Response",
            "UUID": act39_uuid,
            "WFHTTPMethod": "POST",
            "WFJSONValues": {
                "Value": {
                    "WFDictionaryFieldValueItems": [
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "event"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {"string": "SENT_HANDOFF"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "token"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "Type": "Variable",
                                            "VariableName": "Tenant Token",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "phone"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "OutputName": "Customer Phone",
                                            "OutputUUID": act19_uuid,
                                            "Type": "ActionOutput",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "message_id"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "OutputName": "Message ID",
                                            "OutputUUID": act22_uuid,
                                            "Type": "ActionOutput",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "battery_level"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "OutputName": "Battery Level",
                                            "OutputUUID": act2_uuid,
                                            "Type": "ActionOutput",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                    ]
                },
                "WFSerializationType": "WFDictionaryFieldValue",
            },
            "WFURL": "https://assistant-ui-hub.fly.dev/webhook/log",
        },
    }
    actions.append(act39)

    # Action 40: End Repeat
    act40 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.repeat.each",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_repeat,
            "WFControlFlowMode": 2,
        },
    }
    actions.append(act40)

    # Action 41: End If (Has Message)
    act41 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_has_msg,
            "WFControlFlowMode": 2,
        },
    }
    actions.append(act41)

    # --- OTHERWISE BRANCH: INBOUND MODE ---

    # Action 42: Conditional Otherwise (group_branch)
    act42 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_branch,
            "WFControlFlowMode": 1,
        },
    }
    actions.append(act42)

    # Action 43: POST /webhook/inbound
    # Sends: {"token": [Tenant Token], "sender": [Sender], "message": [Content], "source": "ios_shortcut", "battery_level": [Battery]}
    act43_uuid = str(uuid.uuid4()).upper()
    act43 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
        "WFWorkflowActionParameters": {
            "CustomOutputName": "Inbound Webhook Response",
            "ShowHeaders": False,
            "UUID": act43_uuid,
            "WFHTTPMethod": "POST",
            "WFJSONValues": {
                "Value": {
                    "WFDictionaryFieldValueItems": [
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "token"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "Type": "Variable",
                                            "VariableName": "Tenant Token",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "sender"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "Aggrandizements": [
                                                {
                                                    "PropertyName": "Sender",
                                                    "Type": "WFPropertyVariableAggrandizement",
                                                }
                                            ],
                                            "Type": "ExtensionInput",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "message"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "Aggrandizements": [
                                                {
                                                    "PropertyName": "Content",
                                                    "Type": "WFPropertyVariableAggrandizement",
                                                }
                                            ],
                                            "Type": "ExtensionInput",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "source"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {"string": "ios_shortcut"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                        {
                            "WFItemType": 0,
                            "WFKey": {
                                "Value": {"string": "battery_level"},
                                "WFSerializationType": "WFTextTokenString",
                            },
                            "WFValue": {
                                "Value": {
                                    "attachmentsByRange": {
                                        "{0, 1}": {
                                            "OutputName": "Battery Level",
                                            "OutputUUID": act2_uuid,
                                            "Type": "ActionOutput",
                                        }
                                    },
                                    "string": "\ufffc",
                                },
                                "WFSerializationType": "WFTextTokenString",
                            },
                        },
                    ]
                },
                "WFSerializationType": "WFDictionaryFieldValue",
            },
            "WFURL": "https://assistant-ui-hub.fly.dev/webhook/inbound",
        },
    }
    actions.append(act43)

    # Action 44: End If (group_branch)
    act44 = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
        "WFWorkflowActionParameters": {
            "GroupingIdentifier": group_branch,
            "WFControlFlowMode": 2,
        },
    }
    actions.append(act44)

    workflow["WFWorkflowActions"] = actions

    # Write XML plist
    with open(UNIFIED_PLIST_PATH, "wb") as f:
        plistlib.dump(workflow, f, fmt=plistlib.FMT_XML)
    print(f"Saved XML plist: {UNIFIED_PLIST_PATH} ({len(actions)} actions)")

    # Write binary shortcut
    with open(UNIFIED_SHORTCUT_PATH, "wb") as f:
        plistlib.dump(workflow, f, fmt=plistlib.FMT_BINARY)
    print(f"Saved binary shortcut: {UNIFIED_SHORTCUT_PATH}")

    # Copy to distribution directories
    dest_dirs = [
        os.path.join(REPO_ROOT, "frontend", "public"),
        os.path.join(REPO_ROOT, "frontend", "dist"),
        os.path.join(REPO_ROOT, "data", "static"),
    ]

    for d in dest_dirs:
        os.makedirs(d, exist_ok=True)
        shutil.copyfile(UNIFIED_PLIST_PATH, os.path.join(d, "AI_Booking_Relay.plist"))
        shutil.copyfile(UNIFIED_SHORTCUT_PATH, os.path.join(d, "AI_Booking_Relay.shortcut"))
        print(f"Copied artifacts to {d}")


if __name__ == "__main__":
    build_unified_relay_workflow()

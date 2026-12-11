import customtkinter as ctk
import tkinter as tk
from tkinter import simpledialog, messagebox
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    Image = None

import database
import theme
import candidate_media


# ============================================================
# SETTINGS
# ============================================================

ECI_PASSWORD = "angs"
BASE_DIR = Path(__file__).resolve().parent



# ============================================================
# CUSTOMTKINTER SETTINGS
# ============================================================

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


# ============================================================
# MAIN WINDOW
# ============================================================

screen = ctk.CTk()

# Keep hidden until password is entered.
screen.withdraw()

screen.title("DBVS - Election Commission")

screen.configure(
    fg_color="#0b0f14"
)

screen.option_add("*Font", ("Arial", 15))

screen.resizable(
    False,
    False
)

theme.apply_borderless_window(screen, fullscreen=False)


# ============================================================
# SHARED DATABASE ACCESS
# ============================================================
# All election data is read through database.py so the Admin, Voter,
# and ECI panels use the same JSON handling and data normalization.


def load_voters():
    """Return registered voters in list form for the dashboard."""
    try:
        data = database.get_voters()
        if isinstance(data, dict):
            return [item for item in data.values() if isinstance(item, dict)]
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    except Exception as error:
        print("Error loading voters:", error)
    return []


def load_candidates():
    """Return candidates in list form, preserving candidate IDs."""
    try:
        data = database.get_candidates()
        if isinstance(data, dict):
            result = []
            for key, value in data.items():
                if isinstance(value, dict):
                    candidate = value.copy()
                    candidate.setdefault("id", key)
                    result.append(candidate)
            return result
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    except Exception as error:
        print("Error loading candidates:", error)
    return []


def load_votes():
    """Return candidate vote totals from the shared database."""
    try:
        data = database.get_votes()
        return data if isinstance(data, dict) else {}
    except Exception as error:
        print("Error loading votes:", error)
        return {}


def load_voted():
    """Return voter turnout records in list form."""
    try:
        data = database.get_voted()
        if isinstance(data, dict):
            return list(data.values())
        if isinstance(data, list):
            return data
    except Exception as error:
        print("Error loading voted records:", error)
    return []


# ============================================================
# GET TOTAL VOTES
# ============================================================

def get_total_votes(votes):

    total = 0

    for value in votes.values():

        if isinstance(
            value,
            (dict, list)
        ):
            continue

        try:

            total += int(value)

        except (
            ValueError,
            TypeError
        ):

            pass

    return total


# ============================================================
# GET CANDIDATE NAME
# ============================================================

def get_candidate_name(
    candidate,
    position
):

    if not isinstance(candidate, dict):

        return f"Candidate {position}"

    return str(
        candidate.get(
            "name",
            candidate.get(
                "candidate_name",
                f"Candidate {position}"
            )
        )
    )


# ============================================================
# GET CANDIDATE ID
# ============================================================

def get_candidate_id(
    candidate,
    position
):

    if not isinstance(candidate, dict):

        return position

    candidate_id = candidate.get(
        "id",
        position
    )

    try:

        return int(candidate_id)

    except (
        ValueError,
        TypeError
    ):

        return candidate_id


# ============================================================
# GET CANDIDATE VOTE COUNT
# ============================================================

def get_candidate_vote_count(
    candidate,
    votes,
    position
):

    candidate_id = get_candidate_id(
        candidate,
        position
    )

    possible_keys = [
        f"candidate{candidate_id}",
        str(candidate_id),
        candidate_id
    ]

    for key in possible_keys:

        if key in votes:

            try:

                return int(
                    votes[key]
                )

            except (
                ValueError,
                TypeError
            ):

                return 0

    return 0


# ============================================================
# LOAD CANDIDATE PHOTO
# ============================================================

def load_candidate_photo(relative_path):
    """Load a candidate photo fitted into 76x76 without stretching it."""

    return candidate_media.load_photo(relative_path, (76, 76))


# ============================================================
# CONTENT AREA
# ============================================================

# Saffron / white / green gradient strips along the top and bottom edge.
# Packed first so they keep their space around the content area.
theme.install_edge_bars(screen, bg="#0b0f14")

content_frame = ctk.CTkFrame(
    screen,
    fg_color="transparent"
)

content_frame.pack(
    fill="both",
    expand=True,
    padx=30,
    pady=15
)


# ============================================================
# CLEAR CONTENT
# ============================================================

def clear_content():

    try:

        for widget in content_frame.winfo_children():

            widget.destroy()

    except tk.TclError:

        pass


# ============================================================
# MAXIMIZE WINDOW
# ============================================================

def maximize_window():

    screen.update_idletasks()

    theme.apply_borderless_window(screen, fullscreen=False)
    screen.lift()
    screen.focus_force()


# ============================================================
# PASSWORD PROTECTED EXIT
# ============================================================

def authenticate_exit():

    try:

        entered = theme.ask_borderless_password(
            screen,
            "ECI Authentication",
            "Enter ECI Password to exit:",
        )

    except tk.TclError:

        return

    # --------------------------------------------------------
    # Cancel
    # --------------------------------------------------------

    if entered is None:

        return

    # --------------------------------------------------------
    # Correct password
    # --------------------------------------------------------

    if entered == ECI_PASSWORD:

        screen.destroy()

    # --------------------------------------------------------
    # Wrong password
    # --------------------------------------------------------

    else:

        messagebox.showerror(
            "Access Denied",
            "Incorrect ECI password.\n\n"
            "ECI panel will remain open.",
            parent=screen
        )


# ============================================================
# WINDOWS X BUTTON
# ============================================================

def protected_close():

    authenticate_exit()


screen.protocol(
    "WM_DELETE_WINDOW",
    protected_close
)


# ============================================================
# SHOW DASHBOARD
# ============================================================

def show_dashboard():

    clear_content()

    # --------------------------------------------------------
    # LOAD DATA
    # --------------------------------------------------------

    voters = load_voters()

    candidates = load_candidates()

    votes = load_votes()

    voted = load_voted()

    registered_count = len(voters)

    vote_total = get_total_votes(
        votes
    )

    voted_count = len(voted)

    # --------------------------------------------------------
    # Calculate total votes cast
    # --------------------------------------------------------

    if voted_count > 0:

        total_votes_cast = voted_count

    else:

        total_votes_cast = vote_total

    remaining = max(
        registered_count - total_votes_cast,
        0
    )

    if registered_count > 0:

        turnout = (
            total_votes_cast
            / registered_count
        ) * 100

    else:

        turnout = 0


    # ========================================================
    # TOP HEADER
    # ========================================================

    header_frame = ctk.CTkFrame(
        content_frame,
        fg_color="transparent"
    )

    header_frame.pack(
        fill="x",
        pady=(0, 10)
    )


    # --------------------------------------------------------
    # Title
    # --------------------------------------------------------

    title = theme.GradientText(
        header_frame,
        text="DBVS - ELECTION COMMISSION",
        font=("Arial", 30, "bold"),
        bg="#0b0f14"
    )

    title.pack(
        pady=(5, 2)
    )


    subtitle = ctk.CTkLabel(
        header_frame,
        text="Election Monitoring & Results",
        font=("Arial", 17),
        text_color="#9ca3af"
    )

    subtitle.pack(
        pady=(0, 2)
    )


    # --------------------------------------------------------
    # Small refresh button - TOP RIGHT
    # --------------------------------------------------------

    refresh_button = ctk.CTkButton(
        header_frame,
        text="↻",
        width=42,
        height=35,
        font=("Arial", 20, "bold"),
        corner_radius=8,
        fg_color="#1f2937",
        hover_color="#374151",
        command=show_dashboard
    )

    refresh_button.place(
        relx=1.0,
        x=-5,
        y=5,
        anchor="ne"
    )

    # --------------------------------------------------------
    # EXIT / BACK TO MAIN - left of the refresh button.
    # Closes this panel; the DBVS launcher keeps running and
    # shows the main selection screen again.
    # --------------------------------------------------------
    exit_button = ctk.CTkButton(
        header_frame,
        text="⌂  EXIT",
        width=96,
        height=35,
        font=("Arial", 13, "bold"),
        corner_radius=8,
        fg_color="#1f2937",
        hover_color="#374151",
        border_width=1,
        border_color="#374151",
        text_color="#e5e7eb",
        command=exit_to_main
    )
    exit_button.place(
        relx=1.0,
        x=-55,
        y=5,
        anchor="ne"
    )


    # ========================================================
    # STATISTICS
    # ========================================================

    stats_frame = ctk.CTkFrame(
        content_frame,
        fg_color="transparent"
    )

    stats_frame.pack(
        fill="x",
        pady=(5, 10)
    )


    # ========================================================
    # REGISTERED VOTERS
    # ========================================================

    registered_card = ctk.CTkFrame(
        stats_frame,
        fg_color="#151b23",
        corner_radius=12
    )

    registered_card.grid(
        row=0,
        column=0,
        padx=6,
        sticky="nsew"
    )


    ctk.CTkLabel(
        registered_card,
        text="REGISTERED VOTERS",
        font=("Arial", 13, "bold"),
        text_color="#9ca3af"
    ).pack(
        pady=(14, 3)
    )


    ctk.CTkLabel(
        registered_card,
        text=str(registered_count),
        font=("Arial", 30, "bold"),
        text_color="#3b82f6"
    ).pack(
        pady=(0, 14)
    )


    # ========================================================
    # VOTES CAST
    # ========================================================

    votes_card = ctk.CTkFrame(
        stats_frame,
        fg_color="#151b23",
        corner_radius=12
    )

    votes_card.grid(
        row=0,
        column=1,
        padx=6,
        sticky="nsew"
    )


    ctk.CTkLabel(
        votes_card,
        text="VOTES CAST",
        font=("Arial", 13, "bold"),
        text_color="#9ca3af"
    ).pack(
        pady=(14, 3)
    )


    ctk.CTkLabel(
        votes_card,
        text=str(total_votes_cast),
        font=("Arial", 30, "bold"),
        text_color="#22c55e"
    ).pack(
        pady=(0, 14)
    )


    # ========================================================
    # REMAINING
    # ========================================================

    remaining_card = ctk.CTkFrame(
        stats_frame,
        fg_color="#151b23",
        corner_radius=12
    )

    remaining_card.grid(
        row=0,
        column=2,
        padx=6,
        sticky="nsew"
    )


    ctk.CTkLabel(
        remaining_card,
        text="REMAINING",
        font=("Arial", 13, "bold"),
        text_color="#9ca3af"
    ).pack(
        pady=(14, 3)
    )


    ctk.CTkLabel(
        remaining_card,
        text=str(remaining),
        font=("Arial", 30, "bold"),
        text_color="#f59e0b"
    ).pack(
        pady=(0, 14)
    )


    # ========================================================
    # TURNOUT
    # ========================================================

    turnout_card = ctk.CTkFrame(
        stats_frame,
        fg_color="#151b23",
        corner_radius=12
    )

    turnout_card.grid(
        row=0,
        column=3,
        padx=6,
        sticky="nsew"
    )


    ctk.CTkLabel(
        turnout_card,
        text="TURNOUT",
        font=("Arial", 13, "bold"),
        text_color="#9ca3af"
    ).pack(
        pady=(14, 3)
    )


    ctk.CTkLabel(
        turnout_card,
        text=f"{turnout:.1f}%",
        font=("Arial", 30, "bold"),
        text_color="#a855f7"
    ).pack(
        pady=(0, 14)
    )


    for column in range(4):

        stats_frame.grid_columnconfigure(
            column,
            weight=1
        )


    # ========================================================
    # CANDIDATE RESULTS CONTAINER
    # ========================================================

    # This is the important change:
    #
    # The results container uses expand=True and has no
    # artificial bottom padding. Therefore it stretches
    # down toward the bottom of the screen.

    results_container = ctk.CTkFrame(
        content_frame,
        fg_color="#151b23",
        corner_radius=15
    )

    results_container.pack(
        fill="both",
        expand=True,
        pady=(5, 0)
    )


    # ========================================================
    # RESULTS TITLE
    # ========================================================

    ctk.CTkLabel(
        results_container,
        text="CANDIDATE WISE VOTING RESULTS : ",
        font=("Arial", 19, "bold"),
        text_color="#ffffff"
    ).pack(
        pady=(14, 10)
    )


    # ========================================================
    # RESULTS AREA
    # ========================================================

    results_frame = ctk.CTkScrollableFrame(
        results_container,
        fg_color="transparent"
    )

    results_frame.pack(
        fill="both",
        expand=True,
        padx=15,
        pady=(0, 15)
    )


    # ========================================================
    # NO CANDIDATES
    # ========================================================

    if not candidates:

        ctk.CTkLabel(
            results_frame,
            text="No candidates configured.",
            font=("Arial", 17),
            text_color="#9ca3af"
        ).pack(
            pady=50
        )


    # ========================================================
    # CANDIDATE RESULTS
    # ========================================================

    else:

        candidate_results = []


        # ----------------------------------------------------
        # Prepare candidate data
        # ----------------------------------------------------

        for position, candidate in enumerate(
            candidates,
            start=1
        ):

            name = get_candidate_name(
                candidate,
                position
            )

            candidate_id = get_candidate_id(
                candidate,
                position
            )

            vote_count = get_candidate_vote_count(
                candidate,
                votes,
                position
            )

            candidate_results.append(
                {
                    "id": candidate_id,
                    "name": name,
                    "party": str(candidate.get("party", "Independent")),
                    "symbol": str(candidate.get("symbol", "")),
                    "photo": str(candidate.get("photo", "")),
                    "votes": vote_count
                }
            )


        # ----------------------------------------------------
        # Highest vote count
        # ----------------------------------------------------

        highest_votes = max(
            (
                item["votes"]
                for item in candidate_results
            ),
            default=0
        )


        # ----------------------------------------------------
        # Candidate result rows
        # ----------------------------------------------------

        for item in candidate_results:

            row_frame = ctk.CTkFrame(
                results_frame,
                fg_color="#202733",
                corner_radius=12,
                height=105
            )

            row_frame.pack(
                fill="x",
                padx=10,
                pady=7
            )
            row_frame.pack_propagate(False)

            # 1. Election symbol
            symbol_frame = ctk.CTkFrame(
                row_frame,
                fg_color="transparent",
                width=75
            )
            symbol_frame.pack(side="left", padx=(12, 5), fill="y")
            symbol_frame.pack_propagate(False)

            symbol_image = candidate_media.load_symbol_image(
                item["symbol"], (52, 52)
            )

            if symbol_image is not None:
                symbol_label = ctk.CTkLabel(
                    symbol_frame,
                    text="",
                    image=symbol_image
                )
                symbol_label.image = symbol_image
                symbol_label.place(relx=0.5, rely=0.5, anchor="center")
            else:
                ctk.CTkLabel(
                    symbol_frame,
                    text=item["symbol"] or "❔",
                    font=("Arial", 34)
                ).place(relx=0.5, rely=0.5, anchor="center")

            # 2. Party name
            party_frame = ctk.CTkFrame(
                row_frame,
                fg_color="transparent",
                width=155
            )
            party_frame.pack(side="left", padx=8, fill="y")
            party_frame.pack_propagate(False)

            ctk.CTkLabel(
                party_frame,
                text="PARTY",
                font=("Arial", 10, "bold"),
                text_color="#9ca3af"
            ).pack(anchor="w", pady=(25, 2))

            ctk.CTkLabel(
                party_frame,
                text=item["party"],
                font=("Arial", 15, "bold"),
                text_color="#ffffff",
                anchor="w",
                wraplength=145
            ).pack(anchor="w")

            # 3. Candidate photograph
            photo_frame = ctk.CTkFrame(
                row_frame,
                fg_color="transparent",
                width=90
            )
            photo_frame.pack(side="left", padx=8, fill="y")
            photo_frame.pack_propagate(False)

            candidate_photo = load_candidate_photo(item["photo"])

            if candidate_photo is not None:
                photo_label = ctk.CTkLabel(
                    photo_frame,
                    text="",
                    image=candidate_photo,
                    corner_radius=8
                )
                photo_label.image = candidate_photo
                photo_label.place(relx=0.5, rely=0.5, anchor="center")
            else:
                ctk.CTkLabel(
                    photo_frame,
                    text="NO PHOTO",
                    font=("Arial", 10),
                    text_color="#9ca3af"
                ).place(relx=0.5, rely=0.5, anchor="center")

            # 4. Candidate name and leading status
            name_frame = ctk.CTkFrame(
                row_frame,
                fg_color="transparent"
            )
            name_frame.pack(
                side="left",
                fill="both",
                expand=True,
                padx=12
            )

            ctk.CTkLabel(
                name_frame,
                text="CANDIDATE",
                font=("Arial", 10, "bold"),
                text_color="#9ca3af"
            ).pack(anchor="w", pady=(23, 2))

            ctk.CTkLabel(
                name_frame,
                text=item["name"],
                font=("Arial", 18, "bold"),
                text_color="#ffffff",
                anchor="w"
            ).pack(anchor="w")

            if item["votes"] == highest_votes and highest_votes > 0:
                ctk.CTkLabel(
                    name_frame,
                    text="● LEADING",
                    font=("Arial", 10, "bold"),
                    text_color="#22c55e"
                ).pack(anchor="w", pady=(2, 0))

            # 5. Vote count at the far right
            vote_frame = ctk.CTkFrame(
                row_frame,
                fg_color="#172554",
                corner_radius=10,
                width=125
            )
            vote_frame.pack(
                side="right",
                padx=15,
                pady=12,
                fill="y"
            )
            vote_frame.pack_propagate(False)

            ctk.CTkLabel(
                vote_frame,
                text=str(item["votes"]),
                font=("Arial", 25, "bold"),
                text_color="#60a5fa"
            ).pack(pady=(12, 0))

            ctk.CTkLabel(
                vote_frame,
                text="VOTES",
                font=("Arial", 10, "bold"),
                text_color="#93c5fd"
            ).pack()


# ============================================================
# EXIT / BACK TO MAIN
# ============================================================

def exit_to_main():
    """Close the monitoring panel and return to the DBVS launcher.

    The launcher process stays alive and reappears when this one ends.
    The panel's own password prompt is unchanged: it appears again every
    time the Monitoring Panel is opened.
    """

    try:
        screen.destroy()
    except tk.TclError:
        pass


# ============================================================
# START / LOGIN
# ============================================================

def ask_password():

    try:

        entered = theme.ask_borderless_password(
            screen,
            "ECI Authentication",
            "Enter ECI Password:",
        )

    except tk.TclError:

        return


    # --------------------------------------------------------
    # Cancel login
    # --------------------------------------------------------

    if entered is None:

        screen.destroy()

        return


    # --------------------------------------------------------
    # Correct password
    # --------------------------------------------------------

    if entered == ECI_PASSWORD:

        screen.deiconify()

        maximize_window()

        show_dashboard()


    # --------------------------------------------------------
    # Wrong password
    # --------------------------------------------------------

    else:

        messagebox.showerror(
            "Access Denied",
            "Incorrect ECI password.",
            parent=screen
        )

        screen.after(
            100,
            ask_password
        )


# ============================================================
# START APPLICATION
# ============================================================

screen.after(
    100,
    ask_password
)

screen.mainloop()
"""Queries shared by the community prompt views."""


def top_rated_prompts(database, limit=3):
    return database.execute(
        """SELECT p.id, p.title, p.prompt_text, p.tool_slug, p.category, p.created_at,
                  u.username AS author, u.avatar_id AS author_avatar,
                  ROUND(AVG(r.rating), 1) AS average_rating,
                  COUNT(r.user_id) AS rating_count,
                  COALESCE(SUM(r.is_demo), 0) AS demo_rating_count,
                  p.is_demo
           FROM community_prompts AS p
           JOIN users AS u ON u.id = p.user_id
           JOIN community_prompt_ratings AS r ON r.prompt_id = p.id
           GROUP BY p.id, u.id
           ORDER BY AVG(r.rating) DESC, COUNT(r.user_id) DESC, p.id DESC
           LIMIT ?""",
        (limit,),
    ).fetchall()
